"""캐싱 리버스 프록시 연동(/api/proxy/authz, 캐시 채우기 요청) 테스트."""
from ebms_server import constant, db as db_module, quota
from ebms_server.db import Database

from test_auth import client, oauth  # noqa: F401  (fixture 재사용)
from test_client_auth import client_login
from test_quota import MAX_TICKETS, REFILL, add_songs, bearer

SECRET = "proxy-secret"


def authz(client, uri, headers=None, secret=SECRET):
    return client.get(
        "/api/proxy/authz",
        headers={"X-Ebms-Proxy-Secret": secret, "X-Original-URI": uri, **(headers or {})},
    )


def song_sha(song_id=1):
    with db_module.connect() as con, con.cursor() as cur:
        cur.execute("SELECT sha256, size FROM song WHERE id = %s", (song_id,))
        return cur.fetchone()


def test_authz_disabled_without_secret(client, monkeypatch):
    monkeypatch.setattr(constant, "PROXY_SECRET", "")
    assert authz(client, "/api/play/song/1").status_code == 404
    monkeypatch.setattr(constant, "PROXY_SECRET", SECRET)
    assert authz(client, "/api/play/song/1", secret="wrong").status_code == 404


def test_authz_denies(tmp_path, client, monkeypatch):
    monkeypatch.setattr(constant, "PROXY_SECRET", SECRET)
    key, _ = client_login(client, monkeypatch)
    client.cookies.clear()  # 로그인 중 받은 웹 세션 쿠키 없이
    add_songs(tmp_path, 1)

    r = authz(client, "/api/play/song/1")
    assert (r.status_code, r.headers["x-ebms-status"]) == (403, "401")
    r = authz(client, "/api/play/song/1", bearer("bad"))
    assert r.headers["x-ebms-status"] == "401"
    r = authz(client, "/api/play/song/99", bearer(key))
    assert (r.headers["x-ebms-status"], r.headers["x-ebms-detail"]) == ("404", "song not found")
    # 캐시 대상이 아닌 경로
    assert authz(client, "/api/pre/song/1/file", bearer(key)).headers["x-ebms-status"] == "404"


def test_authz_play_charges_tickets(tmp_path, client, monkeypatch):
    monkeypatch.setattr(constant, "PROXY_SECRET", SECRET)
    key, user_id = client_login(client, monkeypatch)
    add_songs(tmp_path, MAX_TICKETS + 2)
    h = bearer(key)

    r = authz(client, "/api/play/song/1", h)
    assert r.status_code == 204
    sha, _ = song_sha(1)
    assert r.headers["x-ebms-sha256"] == sha
    assert r.headers["x-ebms-limit-rate"] == "0"
    # grant 안이라 같은 곡은 다시 차감하지 않고, 304는 차감하지 않습니다.
    assert authz(client, "/api/play/song/1", h).status_code == 204
    assert authz(client, "/api/play/song/2", {**h, "If-None-Match": f'"{song_sha(2)[0]}"'}).status_code == 204
    for song_id in range(3, MAX_TICKETS + 2):
        assert authz(client, f"/api/play/song/{song_id}", h).status_code == 204
    assert quota.ticket_state(user_id).available == 0
    r = authz(client, f"/api/play/song/{MAX_TICKETS + 2}", h)
    assert (r.status_code, r.headers["x-ebms-status"], r.headers["x-ebms-detail"]) == (403, "429", "no download ticket")
    assert 1 <= int(r.headers["x-ebms-retry-after"]) <= REFILL


def test_authz_pre_meters_requested_bytes(tmp_path, client, monkeypatch):
    monkeypatch.setattr(constant, "PROXY_SECRET", SECRET)
    key, user_id = client_login(client, monkeypatch)
    add_songs(tmp_path, 1)
    h = bearer(key)
    blob = Database().open_file("chart_chunk", 0)

    assert authz(client, "/api/pre/chart/0", h).headers["x-ebms-sha256"] == blob.sha256
    assert quota.pre_used(user_id) == blob.size
    authz(client, "/api/pre/chart/0", {**h, "Range": "bytes=0-9"})
    assert quota.pre_used(user_id) == blob.size + 10
    authz(client, "/api/pre/chart/0", {**h, "If-None-Match": f'"{blob.sha256}"'})
    assert quota.pre_used(user_id) == blob.size + 10

    quota.set_overrides(user_id, {"pre_monthly_bytes": 0, "pre_throttled_kbps": 64})
    assert authz(client, "/api/pre/chart/0", h).headers["x-ebms-limit-rate"] == "8000"


def test_fill_request_serves_without_user(tmp_path, client, monkeypatch):
    monkeypatch.setattr(constant, "PROXY_SECRET", SECRET)
    key, user_id = client_login(client, monkeypatch)
    add_songs(tmp_path, 1)
    sha, size = song_sha(1)
    fill = {"X-Ebms-Proxy-Secret": SECRET}

    r = client.get("/api/play/song/1", headers={**fill, "X-Ebms-Expect-Sha256": sha})
    assert r.status_code == 200
    assert len(r.content) == size
    assert client.get("/api/pre/chart/0", headers=fill).status_code == 200
    # 채우기 요청은 티켓·사용량과 무관합니다.
    assert quota.ticket_state(user_id).available == MAX_TICKETS
    assert quota.pre_used(user_id) == 0
    # authz 이후 내용이 바뀌었으면 캐시에 넣지 않도록 409
    assert client.get("/api/play/song/1", headers={**fill, "X-Ebms-Expect-Sha256": "0" * 64}).status_code == 409
    client.cookies.clear()
    # 비밀값이 틀리면 일반 요청처럼 로그인이 필요합니다.
    assert client.get("/api/play/song/1", headers={"X-Ebms-Proxy-Secret": "wrong"}).status_code == 401
    monkeypatch.setattr(constant, "PROXY_SECRET", "")
    assert client.get("/api/play/song/1", headers=fill).status_code == 401
    assert client.get("/api/play/song/1", headers=bearer(key)).status_code == 200


def test_deleted_song_is_gone(tmp_path, client, monkeypatch):
    """지운 곡(결번)은 404 대신 410과 삭제 사유. 프록시가 JSON에 그대로 넣도록 detail은 ASCII로 이스케이프합니다."""
    monkeypatch.setattr(constant, "PROXY_SECRET", SECRET)
    key, user_id = client_login(client, monkeypatch)
    add_songs(tmp_path, 2)
    Database().delete_song(1, '저작권 "요청"')
    Database().delete_song(2)
    h = bearer(key)

    r = authz(client, "/api/play/song/1", h)
    assert r.headers["x-ebms-status"] == "410"
    assert r.headers["x-ebms-detail"] == 'song deleted: \\uc800\\uc791\\uad8c \\"\\uc694\\uccad\\"'
    assert authz(client, "/api/play/song/2", h).headers["x-ebms-detail"] == "song deleted"

    r = client.get("/api/play/song/1", headers=h)
    assert (r.status_code, r.json()["detail"]) == (410, 'song deleted: 저작권 "요청"')
    assert client.get("/api/pre/song/2/file", params={"path": "a.bms"}, headers=h).status_code == 410
    assert client.get("/api/play/song/99", headers=h).status_code == 404
    # 티켓은 쓰지 않습니다.
    state = quota.ticket_state(user_id)
    assert state.available == state.max_tickets


def test_authz_play_charges_once_per_grant(tmp_path, client, monkeypatch):
    """grant 안에서는 몇 번을 받아도(Range 포함) 티켓 하나만 쓰고, 만족할 수 없는 범위는 차감하지 않습니다."""
    monkeypatch.setattr(constant, "PROXY_SECRET", SECRET)
    key, user_id = client_login(client, monkeypatch)
    add_songs(tmp_path, 2)
    h = bearer(key)
    _, size = song_sha(2)
    assert authz(client, "/api/play/song/2", {**h, "Range": f"bytes={size}-"}).status_code == 204
    assert quota.ticket_state(user_id).available == MAX_TICKETS
    for headers in ({**h, "Range": "bytes=0-0"}, h, h, {**h, "Range": f"bytes=1-{size - 1}"}):
        assert authz(client, "/api/play/song/1", headers).status_code == 204
    assert quota.ticket_state(user_id).available == MAX_TICKETS - 1


def test_authz_source_checks_login_only(tmp_path, client, monkeypatch):
    monkeypatch.setattr(constant, "PROXY_SECRET", SECRET)
    key, user_id = client_login(client, monkeypatch)
    client.cookies.clear()
    add_songs(tmp_path, 1)

    assert authz(client, "/api/play/song/1/source").headers["x-ebms-status"] == "401"
    r = authz(client, "/api/play/song/1/source?sha256=" + "0" * 64, bearer(key))
    assert r.status_code == 204
    # 캐시 키는 클라이언트가 보낸 값이 아니라 지금 sha256
    assert r.headers["x-ebms-sha256"] == song_sha(1)[0]
    assert authz(client, "/api/play/song/9/source", bearer(key)).headers["x-ebms-status"] == "404"
    # 티켓·다운로드 기록 없음
    assert client.get("/api/me", headers=bearer(key)).json()["tickets"]["available"] == MAX_TICKETS
    with db_module.connect() as con, con.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM download_log")
        assert cur.fetchone()[0] == 0
