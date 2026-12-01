"""홈서버 곡 전송 슬롯(origin_pool.py)과 /source 경로 판정 테스트."""
import asyncio
import json

from ebms_server import gingerrush, origin_pool
from ebms_server.origin_pool import DISABLED, GENERAL, NO_QUOTA, NO_QUOTA_MODE, OVER, PENDING_SECONDS, QUOTA, Pool

from test_auth import client, oauth  # noqa: F401  (fixture 재사용)
from test_client_auth import client_login
from test_gingerrush import fake_api, package, song_charts
from test_quota import add_songs, admin_login, bearer


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_quota_users_use_general_then_pixeldrain():
    pool = Pool(2, 2, Clock())
    assert pool.acquire(1, QUOTA) == GENERAL
    assert pool.acquire(2, QUOTA) == GENERAL
    # 일반이 다 차면 할당량 있는 사람은 pixeldrain(전용 슬롯은 쓰지 않음)
    assert pool.acquire(3, QUOTA) is None
    # 같은 곡은 슬롯을 같이 씀
    assert pool.acquire(1, QUOTA) == GENERAL


def test_no_quota_users_take_reserved_first():
    pool = Pool(2, 2, Clock())
    assert pool.acquire(1, NO_QUOTA_MODE) == NO_QUOTA
    assert pool.acquire(2, NO_QUOTA_MODE) == NO_QUOTA
    # 할당량 있는 사람의 일반 슬롯은 아직 비어 있음
    assert pool.acquire(3, QUOTA) == GENERAL
    assert pool.acquire(4, NO_QUOTA_MODE) == GENERAL
    # 다 차도 할당량 없는 사람은 서버(슬롯 차지 안 함)
    assert pool.acquire(5, NO_QUOTA_MODE) == OVER
    assert pool.acquire(6, QUOTA) is None
    assert pool.snapshot() == {"general": {"used": 2, "size": 2}, "no_quota": {"used": 2, "size": 2}, "over": 1}


def test_disabled_users_only_get_general():
    pool = Pool(1, 2, Clock())
    assert pool.acquire(1, DISABLED) == GENERAL
    # 전용 슬롯이 비어 있어도 쓰지 않고 busy
    assert pool.acquire(2, DISABLED) is None
    assert pool.acquire(3, NO_QUOTA_MODE) == NO_QUOTA


def test_pending_lease_expires_and_stream_holds():
    clock = Clock()
    pool = Pool(1, 0, clock)
    assert pool.acquire(1, QUOTA) == GENERAL
    assert pool.acquire(2, QUOTA) is None
    clock.now += PENDING_SECONDS + 1
    # 전송이 시작되지 않은 슬롯은 풀림
    assert pool.acquire(2, QUOTA) == GENERAL
    pool.started(2)
    clock.now += PENDING_SECONDS * 10
    assert pool.acquire(3, QUOTA) is None
    pool.finished(2)
    assert pool.acquire(3, QUOTA) == GENERAL


def test_untracked_stream_counts_as_no_quota():
    pool = Pool(1, 1, Clock())
    pool.started(9)
    assert pool.snapshot()["no_quota"]["used"] == 1
    pool.finished(9)
    assert pool.snapshot()["no_quota"]["used"] == 0


def test_track_releases_on_end():
    pool = Pool(1, 0, Clock())

    async def body():
        yield b"a"
        yield b"b"

    async def run():
        out = []
        async for chunk in pool.track(1, body()):
            out.append(chunk)
            assert pool.snapshot()["general"]["used"] == 1
        return out

    assert asyncio.run(run()) == [b"a", b"b"]
    assert pool.snapshot()["general"]["used"] == 0


def test_source_route(tmp_path, client, monkeypatch):
    key, _ = client_login(client, monkeypatch)
    add_songs(tmp_path, 5)
    post, _ = fake_api([[package(10 + i, song_charts(i + 1)) for i in range(5)]])
    gingerrush.refresh(post, sleep=lambda s: None)
    monkeypatch.setattr(origin_pool, "pool", Pool(1, 1, Clock()))
    h = bearer(key)

    def ask(song, quota):
        r = client.head(f"/api/play/song/{song}/source", headers={**h, "X-Ebms-Pixeldrain-Quota": quota})
        return r.headers["x-ebms-route"], json.loads(r.headers["x-ebms-pixeldrain"])

    route, links = ask(1, "1")
    assert route == "server" and links == []
    # 일반 슬롯이 찼으니 할당량 있는 사람은 pixeldrain
    route, links = ask(2, "1")
    assert route == "pixeldrain" and links[0]["name"] == "p11.7z"
    # 할당량 없는 사람은 서버(전용 슬롯)
    assert ask(3, "0")[0] == "server"
    # 전용도 차 있어도 서버
    assert ask(4, "0")[0] == "server"
    # 헤더 없는 옛 클라이언트는 할당량 없음으로 봄
    r = client.head("/api/play/song/2/source", headers=h)
    assert r.headers["x-ebms-route"] == "server"
    # pixeldrain을 끈 사람은 일반 슬롯이 다 찼으면 busy(링크 없음)
    route, links = ask(5, "off")
    assert route == "busy" and links == []
    # 이미 서버에서 보내는 곡은 같이 받으므로 꺼도 서버
    assert ask(2, "off")[0] == "server"


def test_play_download_holds_slot(tmp_path, client, monkeypatch):
    key, _ = client_login(client, monkeypatch)
    add_songs(tmp_path, 1)
    pool = Pool(1, 0, Clock())
    monkeypatch.setattr(origin_pool, "pool", pool)
    r = client.get("/api/play/song/1", headers=bearer(key))
    assert r.status_code == 200
    # 다 보냈으면 슬롯이 풀림
    assert pool.snapshot()["general"]["used"] == 0 and pool.snapshot()["over"] == 0


def test_admin_settings_resize_pool(client, monkeypatch):
    pool = Pool(2, 2, Clock())
    monkeypatch.setattr(origin_pool, "pool", pool)
    admin_login(client, monkeypatch)
    pool.acquire(1, QUOTA)
    r = client.put("/api/admin/settings", json={"origin_slots": 1, "origin_no_quota_slots": 0})
    assert r.status_code == 200 and r.json()["origin_slots"] == 1
    assert pool.snapshot()["general"] == {"used": 1, "size": 1}
    # 줄인 뒤 새 판정은 새 크기로: 일반 1개가 이미 찼고 전용은 0개
    assert pool.acquire(2, QUOTA) is None
    assert pool.acquire(3, NO_QUOTA_MODE) == OVER
    assert client.put("/api/admin/settings", json={"origin_slots": 101}).status_code == 400
    assert client.get("/admin").status_code == 200
