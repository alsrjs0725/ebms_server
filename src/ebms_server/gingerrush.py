"""gingerrush 색인과 곡의 pixeldrain 다운로드 경로.

클라이언트는 곡 zip을 이 순서로 받습니다(ebms_client fetch.rs).
1. 캐싱 프록시(VM)에 곡 zip이 캐시돼 있으면 프록시에서 받습니다(지금과 같이 티켓 차감).
2. 아니면 클라이언트의 pixeldrain 무료 할당량이 남았을 때 gingerrush 패키지(7z)를 pixeldrain에서 받습니다.
   받은 7z에서 매니페스트와 크기·CRC가 같은 파일만 쓰고, 플레이 파일이 하나라도 모자라면 3으로 넘어갑니다.
3. 둘 다 아니면 예전처럼 서버에서 받습니다(프록시가 채움).

1과 2의 판정은 `/api/play/song/{id}/source` 한 번의 HEAD 요청입니다. 프록시가 이 경로를 받아 곡 zip 캐시에
있으면(HIT) 바로 답하고(deploy/proxy/npm/advanced.conf), 없으면 서버까지 와서 여기서 pixeldrain 링크를
X-Ebms-Pixeldrain 헤더(JSON)로 알려줍니다. 프록시가 없으면 서버가 바로 답하므로 항상 캐시 없음입니다.

색인은 gingerrush 공개 API(files/selectList)를 GINGERRUSH_REFRESH_HOURS(기본 30일)마다, 또는 관리자가 누를 때 통째로 다시 받습니다.
곡과 패키지는 차트 sha256으로 잇고, 곡 차트와 많이 겹치는 패키지부터 알려줍니다.
"""
import json
import logging
import threading
import time
import urllib.error
import urllib.request
from typing import Annotated, Callable

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from . import constant, db, download_log, proxy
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
# 받을 링크로 인정하는 주소(다른 곳을 가리키면 버림)
ALLOWED_URL_PREFIXES = ("https://pixeldrain.net/", "https://pixeldrain.com/")
SOURCE_HEADER = "X-Ebms-Pixeldrain"

_lock = threading.Lock()
status: dict = {"state": "idle", "started_at": None, "finished_at": None, "packages": None, "error": None}


def _post(url: str, body: dict) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as res:
        return json.loads(res.read())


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


def parse_package(item: dict) -> tuple[tuple, list[str]] | None:
    """패키지 하나를 (행, 차트 sha256 목록)으로 바꿉니다. 금지됐거나 링크·차트가 없으면 None."""
    if item.get("banned"):
        return None
    url = item.get("downloadURL") or ""
    if not url.startswith(ALLOWED_URL_PREFIXES) or len(url) > 1024:
        return None
    try:
        package_id, size = int(item["id"]), int(item.get("fileSize") or 0)
    except (KeyError, TypeError, ValueError):
        return None
    if size <= 0:
        return None
    charts = sorted({
        s["sha256"].lower()
        for s in item.get("songs") or []
        if isinstance(s.get("sha256"), str) and len(s["sha256"]) == 64
    })
    if not charts:
        return None
    return (package_id, str(item.get("fileName") or "")[:255], size, url), charts


def fetch_index(
    post: Callable[[str, dict], dict] = _post, sleep: Callable[[float], None] = time.sleep
) -> dict[int, tuple[tuple, list[str]]]:
    """gingerrush의 모든 패키지를 받습니다."""
    packages: dict[int, tuple[tuple, list[str]]] = {}
    page, page_count = 1, 1
    while page <= page_count:
        data = _page(post, page, sleep)
        page_count = int(data.get("pageCount") or 0)
        for item in data.get("data") or []:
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
        status.update(state="done", packages=count, error=None)
    except Exception as e:
        logger.exception("gingerrush index refresh failed")
        status.update(state="failed", error=str(e))
    status["finished_at"] = int(time.time())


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
    return {**status, "stored_packages": package_count(), "refresh_hours": constant.GINGERRUSH_REFRESH_HOURS}


def start() -> threading.Event | None:
    """GINGERRUSH_REFRESH_HOURS마다 색인을 다시 받는 스레드를 띄웁니다. 0이면 띄우지 않습니다.
    색인이 비어 있으면 시작 10분 뒤(시작 직후 작업이 끝날 무렵) 먼저 받습니다."""
    if constant.GINGERRUSH_REFRESH_HOURS <= 0:
        return None
    stop = threading.Event()

    def loop():
        wait = 600 if package_count() == 0 else constant.GINGERRUSH_REFRESH_HOURS * 3600
        while not stop.wait(wait):
            kick()
            wait = constant.GINGERRUSH_REFRESH_HOURS * 3600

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
def song_source(song_id: int, user: Annotated[User, Depends(current_user)]):
    """곡 zip을 어디서 받을지. 여기까지 왔으면 프록시 캐시에 없는 것입니다(캐시에 있으면 프록시가 답함).
    pixeldrain 패키지 목록을 X-Ebms-Pixeldrain 헤더(ASCII JSON)로 줍니다. HEAD로 묻기 때문에 본문은 쓰지 않습니다."""
    if db.Database().get_song_files(song_id) is None:
        status_code, detail = proxy.missing_song(song_id)
        raise HTTPException(status_code=status_code, detail=detail)
    found = [{k: s[k] for k in ("name", "size", "url")} for s in sources(song_id)]
    return Response(
        status_code=204,
        headers={SOURCE_HEADER: json.dumps(found, ensure_ascii=True), "X-Ebms-Cached": "0", "Cache-Control": "no-store"},
    )


@router.post("/api/play/song/{song_id}/pixeldrain")
def report_pixeldrain(song_id: int, user: Annotated[User, Depends(current_user)]):
    """클라이언트가 pixeldrain에서 곡을 받아 썼다고 알립니다. 다운로드 기록에만 남기고 티켓은 쓰지 않습니다."""
    if db.Database().get_song_files(song_id) is None:
        status_code, detail = proxy.missing_song(song_id)
        raise HTTPException(status_code=status_code, detail=detail)
    download_log.record(user.id, song_id, "pixeldrain")
    return Response(status_code=204)
