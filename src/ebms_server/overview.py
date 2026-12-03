"""관리자 개요(/admin): 들어오자마자 손봐야 할 것을 한 화면에 모읍니다.

진행 중 작업, 검토 대기 묶음, 최근 24시간 오류, 오늘 곡 다운로드, 확인이 필요한 일(실패한 난이도표,
채우지 않은 처리방침·약관·메인화면 칸, 곧 표시될 공지, 곧 만료될 API 키), 임포트 캐시 사용량.
왼쪽 메뉴 배지(/api/admin/overview/badges)도 같은 요약에서 만듭니다. 로그를 훑는 비용이 있어 잠깐 캐시합니다.
"""
import threading
import time
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from . import api_keys, auth, cache, db, home, importer, logs, policies, staging
from .accounts import User
from .admin import _forbidden, web_admin
from .templating import templates

router = APIRouter()

CACHE_SECONDS = 30
# 이 시간 안에 시작하는 공지, 만료되는 API 키를 "확인할 일"에 올립니다.
SOON_SECONDS = 3 * 86400
KEY_SOON_SECONDS = 14 * 86400
ERROR_WINDOW = 86400
ERROR_LIMIT = 500

_lock = threading.Lock()
_cached: tuple[float, dict] | None = None


def _errors(now: float) -> dict:
    """최근 24시간 ERROR 이상 로그 수(로거별). 많으면 ERROR_LIMIT에서 멈춥니다."""
    cutoff = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - ERROR_WINDOW))
    try:
        found = logs.search(level="ERROR", limit=ERROR_LIMIT)["entries"]
    except (OSError, ValueError):
        return {"count": 0, "loggers": {}, "more": False}
    recent = [e for e in found if e["time"] >= cutoff]
    loggers: dict[str, int] = {}
    for e in recent:
        name = e["logger"].removeprefix("ebms_server.")
        loggers[name] = loggers.get(name, 0) + 1
    return {"count": len(recent), "loggers": loggers, "more": len(recent) >= ERROR_LIMIT}


def _downloads(now: float) -> dict:
    """오늘(서버 시간대 0시부터) 곡 다운로드 요청 수와 결과별 수."""
    t = time.localtime(now)
    midnight = int(time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1)))
    with db.connect() as con, con.cursor() as cur:
        cur.execute("SELECT result, COUNT(*) FROM download_log WHERE at >= %s GROUP BY result", (midnight,))
        by = {result: n for result, n in cur.fetchall()}
    return {"total": sum(by.values()), "by_result": by}


def _tables() -> list[dict]:
    with db.connect() as con, con.cursor() as cur:
        cur.execute("SELECT id, name, error, fetched_at FROM difficulty_table WHERE error IS NOT NULL ORDER BY id")
        return [{"id": i, "name": n, "error": e, "fetched_at": f} for i, n, e, f in cur.fetchall()]


def _notices(now: float) -> dict:
    with db.connect() as con, con.cursor() as cur:
        cur.execute("SELECT id, title, starts_at, ends_at, published FROM notice")
        rows = cur.fetchall()
    live = [r for r in rows if r[4] and (r[2] is None or r[2] <= now) and (r[3] is None or r[3] > now)]
    soon = [
        {"id": r[0], "title": r[1], "starts_at": r[2]}
        for r in rows if r[4] and r[2] is not None and now < r[2] <= now + SOON_SECONDS
    ]
    return {"live": len(live), "soon": soon}


def _docs() -> list[dict]:
    """채우지 않은 칸이 있거나 아직 저장하지 않은 안내 글(처리방침·약관·메인화면)."""
    out = []
    for kind, title in policies.KINDS.items():
        st = policies.state(kind)
        latest = (st["upcoming"][-1] if st["upcoming"] else None) or st["current"]
        body = latest["body"] if latest else policies.template(kind)
        n = len(policies.PLACEHOLDER.findall(body))
        if n or not latest:
            out.append({"kind": kind, "title": title, "placeholders": n, "saved": latest is not None, "href": "/admin/policies"})
    row = home.saved()
    body = row["body"] if row else home.DEFAULT
    n = len(policies.PLACEHOLDER.findall(body))
    if n or not row:
        out.append({"kind": "home", "title": "메인화면 글", "placeholders": n, "saved": row is not None, "href": "/admin/home"})
    return out


def _keys(now: float) -> list[dict]:
    return [
        {"id": k.id, "name": k.name, "expires_at": k.expires_at}
        for k in api_keys.list_keys() if k.expires_at - now <= KEY_SOON_SECONDS
    ]


def _stages() -> dict:
    stages = staging.list_stages()
    ready = [s for s in stages if s["status"] == "ready"]
    return {
        "items": [
            {k: s[k] for k in ("id", "name", "status", "units", "created_at")} | {"attention": s["counts"].get("attention", 0)}
            for s in stages
        ],
        "units": sum(s["units"] for s in ready),
        "attention": sum(s["counts"].get("attention", 0) for s in ready),
    }


def _jobs() -> list[dict]:
    out = []
    for job in importer.list_jobs():
        j = job.json()
        if j["status"] != "running":
            continue
        out.append({
            "id": j["id"], "kind": j["kind"], "name": "var/tmp" if j["kind"] == "tmp" else j["name"],
            "done": j["done"], "total": j["total"], "slow": j["slow"],
            "failed": sum(1 for s in j["songs"] if s.get("error")),
        })
    return out


def build(now: float | None = None) -> dict:
    now = time.time() if now is None else now
    return {
        "jobs": _jobs(),
        "stages": _stages(),
        "errors": _errors(now),
        "downloads": _downloads(now),
        "tables": _tables(),
        "notices": _notices(now),
        "docs": _docs(),
        "api_keys": _keys(now),
        "cache": cache.status(),
        "at": int(now),
    }


def summary(fresh: bool = False) -> dict:
    """build()를 CACHE_SECONDS 동안 재사용합니다(메뉴 배지가 화면마다 부르므로)."""
    global _cached
    with _lock:
        if not fresh and _cached and time.monotonic() - _cached[0] < CACHE_SECONDS:
            return _cached[1]
    data = build()
    with _lock:
        _cached = (time.monotonic(), data)
    return data


def badges(data: dict) -> dict[str, list]:
    """메뉴 키 → [수, 색]. 0이면 화면에서 숨깁니다."""
    docs = data["docs"]
    return {
        "import": [data["stages"]["units"], "primary"],
        "tables": [len(data["tables"]), "danger"],
        "policies": [sum(d["placeholders"] or 1 for d in docs if d["kind"] != "home"), "warning"],
        "home": [sum(d["placeholders"] or 1 for d in docs if d["kind"] == "home"), "warning"],
        "logs": [data["errors"]["count"], "danger"],
        "api-keys": [len(data["api_keys"]), "secondary"],
    }


@router.get("/admin", response_class=HTMLResponse)
def overview_page(
    request: Request,
    session: Annotated[tuple[User, int] | None, Depends(auth.optional_session)],
):
    if session is None:
        return auth._login_redirect(request)
    if not session[0].is_admin:
        return _forbidden(request)
    return templates.TemplateResponse(
        request=request,
        name="pages/admin_overview.html",
        context={"user": session[0], "o": summary(fresh=True)},
    )


@router.get("/api/admin/overview")
def get_overview(admin: Annotated[User, Depends(web_admin)]):
    return summary(fresh=True)


@router.get("/api/admin/overview/badges")
def get_badges(admin: Annotated[User, Depends(web_admin)]):
    return badges(summary())
