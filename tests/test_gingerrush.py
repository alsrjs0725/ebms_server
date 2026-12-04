"""gingerrush 색인과 곡의 pixeldrain 다운로드 경로(/api/play/song/{id}/source) 테스트."""
import json

from ebms_server import db as db_module, gingerrush

from test_auth import client, oauth  # noqa: F401  (fixture 재사용)
from test_client_auth import client_login
from test_quota import MAX_TICKETS, add_songs, admin_login, bearer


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
    assert gingerrush.parse_package(package(1, ["short"])) is None
    assert gingerrush.parse_package(package(1, ["z" * 64])) is None
    assert gingerrush.parse_package(package(1, [sha], size=0)) is None
    assert gingerrush.parse_package(package(-1, [sha])) is None
    assert gingerrush.parse_package(package(2**32, [sha])) is None
    assert gingerrush.parse_package("not a dict") is None
    assert gingerrush.parse_package({**package(1, [sha]), "songs": ["x", None]}) is None
    for url in (
        "https://evil.example/x.7z",
        "http://pixeldrain.net/api/filesystem/x.7z",
        "https://pixeldrain.net.evil.example/api/filesystem/x.7z",
        "https://user@pixeldrain.net/api/filesystem/x.7z",
        "https://pixeldrain.net:8443/api/filesystem/x.7z",
        "https://pixeldrain.net/api/user/x",
        "https://pixeldrain.net/api/filesystem/a b.7z",
        "https://pixeldrain.net/api/filesystem/a\r\nX: y",
        "https://pixeldrain.net/api/filesystem/" + "a" * 600,
    ):
        assert gingerrush.parse_package(package(1, [sha], url=url)) is None, url
    assert gingerrush.parse_package(package(1, [sha], url="https://pixeldrain.com/api/file/abc"))
    item = {**package(1, [sha]), "fileName": "../a/b\\c\x00" + "x" * 300}
    name = gingerrush.parse_package(item)[0][1]
    assert "/" not in name and "\\" not in name and "\x00" not in name and len(name) == 120


def test_fetch_index_limits():
    import pytest

    with pytest.raises(ValueError):
        gingerrush.fetch_index(lambda url, body: {"data": [], "pageCount": 10**9}, sleep=lambda s: None)
    with pytest.raises(ValueError):
        gingerrush.fetch_index(lambda url, body: ["not", "a", "dict"], sleep=lambda s: None)


def test_no_redirect():
    import pytest

    handler = gingerrush._NoRedirect()
    req = gingerrush.urllib.request.Request("https://gingerrush.com/api/v1/files/selectList")
    with pytest.raises(gingerrush.urllib.error.HTTPError):
        handler.redirect_request(req, None, 302, "Found", {}, "http://127.0.0.1/")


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

    # 홈서버 일반 슬롯이 없으면 할당량 있는 사람은 pixeldrain으로
    from ebms_server import origin_pool

    monkeypatch.setattr(origin_pool, "pool", origin_pool.Pool(0, 0))
    r = client.head("/api/play/song/2/source", headers={**bearer(key), "X-Ebms-Pixeldrain-Quota": "1"})
    assert r.status_code == 204
    assert r.headers["x-ebms-route"] == "pixeldrain"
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
    # 받을 패키지가 없으면 할당량이 있다고 해도 서버
    r = client.head("/api/play/song/1/source", headers={**bearer(key), "X-Ebms-Pixeldrain-Quota": "1"})
    assert json.loads(r.headers["x-ebms-pixeldrain"]) == []
    assert r.headers["x-ebms-route"] == "server"


def test_claim_pixeldrain_uses_ticket(tmp_path, client, monkeypatch):
    key, user_id = client_login(client, monkeypatch)
    add_songs(tmp_path, MAX_TICKETS + 2)
    # 마지막 곡만 패키지가 없습니다.
    post, _ = fake_api([[package(10 + i, song_charts(i + 1)) for i in range(MAX_TICKETS + 1)]])
    gingerrush.refresh(post, sleep=lambda s: None)
    h = bearer(key)

    assert client.post("/api/play/song/1/pixeldrain", headers=h).status_code == 204
    # 같은 곡은 grant 안이라 재차감 없음(pixeldrain 실패 뒤 서버에서 받아도 마찬가지)
    assert client.post("/api/play/song/1/pixeldrain", headers=h).status_code == 204
    assert client.get("/api/play/song/1", headers=h).status_code == 200
    assert client.get("/api/me", headers=h).json()["tickets"]["available"] == MAX_TICKETS - 1
    # 패키지 없는 곡은 404, 차감 없음
    assert client.post(f"/api/play/song/{MAX_TICKETS + 2}/pixeldrain", headers=h).status_code == 404
    for song in range(2, MAX_TICKETS + 1):
        assert client.post(f"/api/play/song/{song}/pixeldrain", headers=h).status_code == 204
    r = client.post(f"/api/play/song/{MAX_TICKETS + 1}/pixeldrain", headers=h)
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    with db_module.connect() as con, con.cursor() as cur:
        cur.execute("SELECT song_id, result FROM download_log WHERE user_id = %s ORDER BY id", (user_id,))
        rows = cur.fetchall()
    assert rows[:3] == ((1, "pixeldrain"), (1, "pixeldrain_free"), (1, "free"))
    assert rows[-1] == (MAX_TICKETS + 1, "no_ticket")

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
