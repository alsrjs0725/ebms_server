"""gingerrush 색인과 곡의 pixeldrain 다운로드 경로.

클라이언트는 곡 zip을 이 순서로 받습니다(ebms_client fetch.rs).
1. 캐싱 프록시(VM)에 곡 zip이 캐시돼 있으면 프록시에서 받습니다.
2. 캐시에 없으면 서버가 홈서버 전송 슬롯(origin_pool.py)을 보고 정합니다. pixeldrain 할당량이 남은 사람은 일반 슬롯이
   비었으면 서버, 아니면 pixeldrain에서 gingerrush 패키지(7z)를 받습니다(POST …/pixeldrain으로 티켓 차감).
   받은 7z에서 매니페스트와 크기·CRC가 같은 파일만 쓰고, 플레이 파일이 하나라도 모자라면 서버에서 받습니다.
3. 할당량이 없는 사람은 서버에서 받습니다(전용 슬롯 먼저).
어느 경로든 곡 1개에 티켓 1개입니다.

1과 2의 판정은 `/api/play/song/{id}/source` 한 번의 HEAD 요청입니다. 프록시가 먼저 /api/proxy/authz로 로그인을
확인하고(티켓·사용량 없음) 그 곡의 지금 sha256으로 곡 zip 캐시를 찾아, 있으면(HIT) 본문 없이 답합니다
(deploy/proxy/npm/advanced.conf). 없으면 서버까지 와서 여기서 pixeldrain 링크를 X-Ebms-Pixeldrain 헤더(JSON)로
알려줍니다. 프록시가 없으면 서버가 바로 답하므로 항상 캐시 없음입니다.

색인은 gingerrush 공개 API(files/selectList)를 GINGERRUSH_REFRESH_HOURS(기본 30일)마다, 또는 관리자가 누를 때 통째로 다시 받습니다.
곡과 패키지는 차트 sha256으로 잇고, 곡 차트와 많이 겹치는 패키지부터 알려줍니다.
"""
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Annotated, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from . import constant, db, download_log, origin_pool, proxy, quota, runtime_settings
from .accounts import User
from .auth import current_user

logger = logging.getLogger(__name__)

router = APIRouter()

PAGE_SIZE = 100
# 빠르게 긁으면 Cloudflare 521이 나므로 쪽 사이에 쉬고, 실패하면 늘려 가며 다시 시도합니다.
PAGE_INTERVAL = 2.0
PAGE_RETRIES = 6
FETCH_TIMEOUT = 60
USER_AGENT = "ebms-server"
# 한 쪽 응답(100패키지, 차트 정보 포함 보통 1MB 안팎)과 쪽 수의 상한. 넘으면 실패로 보고 기존 색인을 둡니다.
MAX_PAGE_BYTES = 32 * 1024 * 1024
MAX_PAGES = 2000
# 받을 링크로 인정하는 주소(호스트·경로). 다른 곳을 가리키면 버립니다.
ALLOWED_HOSTS = ("pixeldrain.net", "pixeldrain.com")
ALLOWED_PATH_PREFIXES = ("/api/filesystem/", "/api/file/")
# 헤더 하나에 패키지 GINGERRUSH_MAX_SOURCES개가 들어가도 프록시 버퍼(4KB)를 넘지 않게
MAX_URL_LENGTH = 512
MAX_NAME_LENGTH = 120
MAX_ERROR_LENGTH = 300
SOURCE_HEADER = "X-Ebms-Pixeldrain"
ROUTE_HEADER = "X-Ebms-Route"
QUOTA_HEADER = "x-ebms-pixeldrain-quota"
_SHA256_RE = re.compile(r"[0-9a-fA-F]{64}")
_URL_SAFE_RE = re.compile(r"[\x21-\x7e]+")
_NAME_UNSAFE_RE = re.compile(r"[\x00-\x1f\x7f/\\]")

_lock = threading.Lock()
status: dict = {"state": "idle", "started_at": None, "finished_at": None, "packages": None, "error": None}


def _post(url: str, body: dict) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    with _opener.open(req, timeout=FETCH_TIMEOUT) as res:
        data = res.read(MAX_PAGE_BYTES + 1)
    if len(data) > MAX_PAGE_BYTES:
        raise ValueError(f"response larger than {MAX_PAGE_BYTES} bytes")
    return json.loads(data)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """리다이렉트를 따라가지 않습니다(gingerrush가 내부 주소로 보내도 요청하지 않게)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"redirect refused: {newurl}", headers, fp)


_opener = urllib.request.build_opener(_NoRedirect)


def _page(post: Callable[[str, dict], dict], page: int, sleep: Callable[[float], None]) -> dict:
    url = f"{constant.GINGERRUSH_API}/files/selectList"
    for attempt in range(PAGE_RETRIES):
        try:
            return post(url, {"pageRequest": {"page": page, "pageSize": PAGE_SIZE}})
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            if attempt == PAGE_RETRIES - 1:
                raise RuntimeError(f"gingerrush page {page}: {e}") from e
            sleep(PAGE_INTERVAL * 2 ** (attempt + 1))
    raise AssertionError


def valid_url(url: object) -> bool:
    """pixeldrain 파일 주소인지. https, 허용 호스트, 기본 포트, 사용자 정보 없음, 인쇄 가능한 ASCII만."""
    if not isinstance(url, str) or len(url) > MAX_URL_LENGTH or not _URL_SAFE_RE.fullmatch(url):
        return False
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.hostname in ALLOWED_HOSTS
        and parts.netloc == parts.hostname
        and port is None
        and parts.path.startswith(ALLOWED_PATH_PREFIXES)
    )


def safe_name(name: object) -> str:
    """클라이언트에 보여 줄 패키지 이름. 경로 구분자·제어 문자를 빼고 짧게 자릅니다."""
    if not isinstance(name, str):
        return ""
    return _NAME_UNSAFE_RE.sub("_", name).strip()[:MAX_NAME_LENGTH]


def parse_package(item: object) -> tuple[tuple, list[str]] | None:
    """패키지 하나를 (행, 차트 sha256 목록)으로 바꿉니다. 형식이 맞지 않거나 금지됐거나 링크·차트가 없으면 None."""
    if not isinstance(item, dict) or item.get("banned"):
        return None
    url = item.get("downloadURL")
    if not valid_url(url):
        return None
    try:
        package_id, size = int(item["id"]), int(item.get("fileSize") or 0)
    except (KeyError, TypeError, ValueError):
        return None
    if not (0 <= package_id <= 0xFFFFFFFF and 0 < size < 2**63):
        return None
    songs = item.get("songs")
    charts = sorted({
        s["sha256"].lower()
        for s in (songs if isinstance(songs, list) else [])
        if isinstance(s, dict) and isinstance(s.get("sha256"), str) and _SHA256_RE.fullmatch(s["sha256"])
    })
    if not charts:
        return None
    return (package_id, safe_name(item.get("fileName")), size, url), charts


def fetch_index(
    post: Callable[[str, dict], dict] = _post, sleep: Callable[[float], None] = time.sleep
) -> dict[int, tuple[tuple, list[str]]]:
    """gingerrush의 모든 패키지를 받습니다."""
    packages: dict[int, tuple[tuple, list[str]]] = {}
    page, page_count = 1, 1
    while page <= page_count:
        data = _page(post, page, sleep)
        if not isinstance(data, dict):
            raise ValueError(f"gingerrush page {page}: not an object")
        try:
            page_count = int(data.get("pageCount") or 0)
        except (TypeError, ValueError):
            raise ValueError(f"gingerrush page {page}: bad pageCount")
        if page_count > MAX_PAGES:
            raise ValueError(f"gingerrush pageCount {page_count} > {MAX_PAGES}")
        items = data.get("data")
        for item in items if isinstance(items, list) else []:
            parsed = parse_package(item)
            if parsed is not None:
                packages[parsed[0][0]] = parsed
        page += 1
        if page <= page_count:
            sleep(PAGE_INTERVAL)
    return packages


def _insert(cur, target: str, rows: list[tuple], batch: int = 1000) -> None:
    for i in range(0, len(rows), batch):
        part = rows[i : i + batch]
        one = "(" + ", ".join(["%s"] * len(part[0])) + ")"
        cur.execute(f"INSERT INTO {target} VALUES " + ", ".join([one] * len(part)), [v for row in part for v in row])


def store_index(packages: dict[int, tuple[tuple, list[str]]]) -> None:
    """색인을 통째로 바꿉니다."""
    with db.connect() as con, con.cursor() as cur:
        cur.execute("DELETE FROM gingerrush_chart")
        cur.execute("DELETE FROM gingerrush_package")
        rows = [row for row, _ in packages.values()]
        charts = [(sha, row[0]) for row, shas in packages.values() for sha in shas]
        _insert(cur, "gingerrush_package (id, file_name, size, url)", rows)
        _insert(cur, "gingerrush_chart (sha256, package_id)", charts)
        con.commit()


def refresh(post: Callable[[str, dict], dict] = _post, sleep: Callable[[float], None] = time.sleep) -> int:
    packages = fetch_index(post, sleep)
    if not packages:
        # 빈 응답으로 기존 색인을 지우지 않습니다.
        raise RuntimeError("gingerrush returned no packages")
    store_index(packages)
    logger.info(f"gingerrush index refreshed: {len(packages)} packages")
    return len(packages)


def _run() -> None:
    try:
        count = refresh()
        result = {"state": "done", "packages": count, "error": None}
    except Exception as e:
        logger.exception("gingerrush index refresh failed")
        result = {"state": "failed", "error": str(e)[:MAX_ERROR_LENGTH]}
    with _lock:
        status.update(result, finished_at=int(time.time()))


def kick() -> bool:
    """색인 받기를 백그라운드로 시작합니다. 이미 받는 중이면 False."""
    with _lock:
        if status["state"] == "running":
            return False
        status.update(state="running", started_at=int(time.time()), finished_at=None, error=None)
    threading.Thread(target=_run, name="gingerrush_index", daemon=True).start()
    return True


def package_count() -> int:
    with db.connect() as con, con.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM gingerrush_package")
        return cur.fetchone()[0]


def summary() -> dict:
    """관리자 화면용 상태. 받는 중·마지막 결과(이번 실행 기준)와 저장된 패키지 수."""
    with _lock:
        current = dict(status)
    return {
        **current,
        "stored_packages": package_count(),
        "refresh_hours": runtime_settings.get("gingerrush_refresh_hours"),
        "origin_pool": origin_pool.pool.snapshot(),
    }


def start() -> threading.Event:
    """관리자 설정 gingerrush_refresh_hours(기본 EBMS_GINGERRUSH_REFRESH_HOURS)마다 색인을 다시 받는 스레드를 띄웁니다.
    0이면 쉬고, 다시 켜면 이어서 돕니다. 켜져 있고 색인이 비어 있으면 시작 10분 뒤(시작 직후 작업이 끝날 무렵) 먼저 받습니다."""
    stop = threading.Event()

    def loop():
        if runtime_settings.get("gingerrush_refresh_hours") > 0 and package_count() == 0:
            if stop.wait(600):
                return
            kick()
        while not runtime_settings.wait_hours(stop, "gingerrush_refresh_hours"):
            kick()

    threading.Thread(target=loop, name="gingerrush_refresh", daemon=True).start()
    return stop


def sources(song_id: int) -> list[dict]:
    """곡을 받을 수 있는 pixeldrain 패키지. 곡 차트와 많이 겹치는 순, 같으면 작은 순으로 GINGERRUSH_MAX_SOURCES개."""
    with db.connect() as con, con.cursor() as cur:
        cur.execute(
            "SELECT p.id, p.file_name, p.size, p.url, COUNT(*) AS n"
            " FROM chart c JOIN gingerrush_chart g ON g.sha256 = c.id"
            " JOIN gingerrush_package p ON p.id = g.package_id"
            " WHERE c.song_id = %s GROUP BY p.id, p.file_name, p.size, p.url"
            " ORDER BY n DESC, p.size ASC, p.id ASC LIMIT %s",
            (song_id, constant.GINGERRUSH_MAX_SOURCES),
        )
        return [
            {"id": r[0], "name": r[1], "size": r[2], "url": r[3], "charts": r[4]} for r in cur.fetchall()
        ]


# ---- 클라이언트 API ----

@router.api_route("/api/play/song/{song_id}/source", methods=["GET", "HEAD"])
def song_source(song_id: int, request: Request, user: Annotated[User, Depends(current_user)]):
    """곡 zip을 어디서 받을지. 여기까지 왔으면 프록시 캐시에 없는 것입니다(캐시에 있으면 프록시가 답함).

    클라이언트는 자기 pixeldrain 할당량이 남았는지 X-Ebms-Pixeldrain-Quota(1/0, 사용자가 pixeldrain을 껐으면 off)로
    알립니다. 서버는 홈서버 전송 슬롯(origin_pool.py)을 보고 정해 X-Ebms-Route(server/pixeldrain/busy)로 답하고, pixeldrain이면 패키지 목록을
    X-Ebms-Pixeldrain 헤더(ASCII JSON)로 줍니다(server면 빈 목록). HEAD로 묻기 때문에 본문은 쓰지 않습니다."""
    if db.Database().get_song_files(song_id) is None:
        status_code, detail = proxy.missing_song(song_id)
        raise HTTPException(status_code=status_code, detail=detail)
    found = [{k: s[k] for k in ("name", "size", "url")} for s in sources(song_id)]
    given = request.headers.get(QUOTA_HEADER, "").strip().lower()
    if given == "off":
        mode = origin_pool.DISABLED
    elif given == "1" and found:
        mode = origin_pool.QUOTA
    else:
        # 할당량 없음, 받을 패키지 없음, 헤더 없는 옛 클라이언트
        mode = origin_pool.NO_QUOTA_MODE
    slot = origin_pool.pool.acquire(song_id, mode)
    if slot is not None:
        route = "server"
    else:
        route = "pixeldrain" if mode == origin_pool.QUOTA else "busy"
    return Response(
        status_code=204,
        headers={
            SOURCE_HEADER: json.dumps(found if route == "pixeldrain" else [], ensure_ascii=True),
            ROUTE_HEADER: route,
            "X-Ebms-Cached": "0",
            "Cache-Control": "no-store",
        },
    )


@router.post("/api/play/song/{song_id}/pixeldrain")
def claim_pixeldrain(song_id: int, user: Annotated[User, Depends(current_user)]):
    """클라이언트가 곡을 pixeldrain에서 받기 직전에 부릅니다. 서버에서 받을 때와 같이 티켓 1개를 씁니다
    (grant_seconds 안의 같은 곡은 재차감 없음, 그래서 pixeldrain이 실패해 서버로 넘어가도 두 번 쓰지 않음).
    티켓이 없으면 429 + Retry-After, 알려 줄 패키지가 없는 곡이면 404이고 둘 다 차감하지 않습니다."""
    if db.Database().get_song_files(song_id) is None:
        status_code, detail = proxy.missing_song(song_id)
        raise HTTPException(status_code=status_code, detail=detail)
    if not sources(song_id):
        raise HTTPException(status_code=404, detail="no pixeldrain source")
    try:
        charged = quota.charge_play(user.id, song_id)
    except quota.NoTicket as e:
        download_log.record(user.id, song_id, "no_ticket")
        raise HTTPException(status_code=429, detail="no download ticket", headers={"Retry-After": str(e.retry_after)})
    download_log.record(user.id, song_id, "pixeldrain" if charged else "pixeldrain_free")
    return Response(status_code=204)
