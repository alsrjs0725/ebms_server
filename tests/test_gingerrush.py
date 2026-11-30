"""gingerrush 색인과 곡의 pixeldrain 다운로드 경로(/api/play/song/{id}/source) 테스트."""
import json

from ebms_server import db as db_module, gingerrush

from test_auth import client, oauth  # noqa: F401  (fixture 재사용)
from test_client_auth import client_login
from test_quota import add_songs, admin_login, bearer


def song_charts(song_id):
    with db_module.connect() as con, con.cursor() as cur:
        cur.execute("SELECT id FROM chart WHERE song_id = %s ORDER BY id", (song_id,))
        return [r[0] for r in cur.fetchall()]


def package(pid, charts, size=100, url=None, banned=0):
    return {
        "id": pid,
        "fileName": f"p{pid}.7z",
        "fileSize": size,
        "banned": banned,
        "downloadURL": url or f"https://pixeldrain.net/api/filesystem/x/p{pid}.7z",
        "songs": [{"sha256": c} for c in charts],
    }


def fake_api(pages):
    calls = []

    def post(url, body):
        page = body["pageRequest"]["page"]
        calls.append(page)
        return {"data": pages[page - 1], "pageCount": len(pages)}

    return post, calls


def test_parse_package_filters():
    sha = "a" * 64
    assert gingerrush.parse_package(package(1, [sha]))[1] == [sha]
    assert gingerrush.parse_package(package(1, [sha], banned=1)) is None
    assert gingerrush.parse_package(package(1, [sha], url="https://evil.example/x.7z")) is None
    assert gingerrush.parse_package(package(1, ["short"])) is None
    assert gingerrush.parse_package(package(1, [sha], size=0)) is None


def test_refresh_and_sources(tmp_path, client, monkeypatch):
    key, user_id = client_login(client, monkeypatch)
    add_songs(tmp_path, 2)
    c1 = song_charts(1)
    c2 = song_charts(2)
    other = "f" * 64
    pages = [
        [package(10, c1[:1] + [other], size=500), package(11, c1, size=900)],
        [package(12, c2, size=50), package(13, c1, banned=1)],
    ]
    post, calls = fake_api(pages)
    assert gingerrush.refresh(post, sleep=lambda s: None) == 3
    assert calls == [1, 2]

    # 곡 1 차트와 더 많이 겹치는 패키지(11)가 먼저
    found = gingerrush.sources(1)
    assert [s["id"] for s in found] == ([11, 10] if len(c1) > 1 else [10, 11])

    r = client.head("/api/play/song/2/source", headers=bearer(key))
    assert r.status_code == 204
    assert r.headers["x-ebms-cached"] == "0"
    assert json.loads(r.headers["x-ebms-pixeldrain"]) == [
        {"name": "p12.7z", "size": 50, "url": "https://pixeldrain.net/api/filesystem/x/p12.7z"}
    ]
    assert client.get("/api/play/song/99/source", headers=bearer(key)).status_code == 404
    client.cookies.clear()
    assert client.head("/api/play/song/2/source").status_code == 401

    # 빈 응답은 기존 색인을 지우지 않음
    post, _ = fake_api([[]])
    try:
        gingerrush.refresh(post, sleep=lambda s: None)
    except RuntimeError:
        pass
    assert gingerrush.package_count() == 3


def test_source_without_index(tmp_path, client, monkeypatch):
    key, _ = client_login(client, monkeypatch)
    add_songs(tmp_path, 1)
    r = client.head("/api/play/song/1/source", headers=bearer(key))
    assert json.loads(r.headers["x-ebms-pixeldrain"]) == []


def test_report_pixeldrain_logs_without_ticket(tmp_path, client, monkeypatch):
    key, user_id = client_login(client, monkeypatch)
    add_songs(tmp_path, 1)
    assert client.post("/api/play/song/1/pixeldrain", headers=bearer(key)).status_code == 204
    with db_module.connect() as con, con.cursor() as cur:
        cur.execute("SELECT user_id, song_id, result FROM download_log")
        assert cur.fetchall() == ((user_id, 1, "pixeldrain"),)
    assert client.post("/api/play/song/9/pixeldrain", headers=bearer(key)).status_code == 404


def test_page_retries(monkeypatch):
    attempts = []

    def post(url, body):
        attempts.append(1)
        if len(attempts) < 3:
            raise gingerrush.urllib.error.URLError("521")
        return {"data": [], "pageCount": 1}

    assert gingerrush.fetch_index(post, sleep=lambda s: None) == {}
    assert len(attempts) == 3


def test_admin_status(client, monkeypatch):
    admin_login(client, monkeypatch)
    monkeypatch.setattr(gingerrush, "kick", lambda: True)
    r = client.post("/api/admin/gingerrush/refresh")
    assert r.status_code == 200
    assert r.json()["stored_packages"] == 0
    assert r.json()["refresh_hours"] == 720
    page = client.get("/admin/tables")
    assert page.status_code == 200
    assert "data-gingerrush-refresh" in page.text and "30.0일마다" in page.text
