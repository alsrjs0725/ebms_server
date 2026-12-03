"""관리자 개요(/admin)와 메뉴 배지 테스트."""
import time

from ebms_server import overview

from test_auth import client, oauth  # noqa: F401  (fixture 재사용)
from test_quota import admin_login


def test_overview_admin_only(client, monkeypatch):
    assert client.get("/api/admin/overview").status_code == 401
    assert client.get("/api/admin/overview/badges").status_code == 401
    oauth(client, monkeypatch, "google", "u1")
    assert client.get("/admin").status_code == 403
    assert client.get("/api/admin/overview").status_code == 403


def test_overview(client, monkeypatch):
    admin_login(client, monkeypatch)
    now = int(time.time())
    client.post("/api/admin/notices", json={"title": "곧 점검", "starts_at": now + 3600})
    client.post("/api/admin/notices", json={"title": "지금", "body": "x"})

    data = client.get("/api/admin/overview").json()
    assert set(data) >= {"jobs", "stages", "errors", "downloads", "tables", "notices", "docs", "api_keys", "cache"}
    assert data["notices"]["live"] == 1 and [n["title"] for n in data["notices"]["soon"]] == ["곧 점검"]
    assert data["downloads"]["total"] == 0 and data["stages"]["units"] == 0
    # 처리방침·약관을 아직 저장하지 않았으면 확인할 일에 올라갑니다.
    assert {d["kind"] for d in data["docs"]} >= {"privacy", "terms"}

    page = client.get("/admin")
    assert page.status_code == 200
    assert "개요" in page.text and "곧 점검" in page.text and 'href="/admin" aria-current="page"' in page.text

    badges = client.get("/api/admin/overview/badges").json()
    assert badges["policies"][0] >= 2 and badges["import"] == [0, "primary"]


def test_summary_is_cached(monkeypatch):
    calls = []
    monkeypatch.setattr(overview, "build", lambda: calls.append(1) or {"n": len(calls)})
    monkeypatch.setattr(overview, "_cached", None)
    assert overview.summary() == {"n": 1}
    assert overview.summary() == {"n": 1}
    assert overview.summary(fresh=True) == {"n": 2}
