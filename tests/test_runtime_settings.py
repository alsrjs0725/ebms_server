import threading
import time

from ebms_server import cache, constant, preview, runtime_settings, tables

from test_auth import client  # noqa: F401  (fixture 재사용)
from test_quota import admin_login


def test_env_is_default_until_saved(client, monkeypatch):
    monkeypatch.setattr(constant, "RETENTION_SESSION_DAYS", 30)
    assert runtime_settings.get("retention_session_days") == 30
    runtime_settings.update({"retention_session_days": 7, "preview_enabled": True, "table_refresh_hours": 1.5})
    assert runtime_settings.get("retention_session_days") == 7
    # 서버를 다시 띄워도(load) 저장한 값을 씁니다.
    runtime_settings._saved.clear()
    runtime_settings.load()
    assert runtime_settings.get("retention_session_days") == 7
    assert runtime_settings.get("preview_enabled") is True
    assert runtime_settings.get("table_refresh_hours") == 1.5
    # None이면 저장한 값을 지우고 환경변수를 따릅니다.
    snap = runtime_settings.update({"retention_session_days": None})
    assert snap["retention_session_days"] == {"value": 30, "saved": None, "default": 30}
    runtime_settings._saved.clear()
    runtime_settings.load()
    assert "retention_session_days" not in runtime_settings._saved


def test_validate():
    for name, value in [
        ("unknown", 1), ("retention_grant_days", -2), ("retention_session_days", 1.5),
        ("preview_enabled", 1), ("cache_max_bytes", "1"), ("store_gc_hours", True),
    ]:
        try:
            runtime_settings.validate(name, value)
        except ValueError:
            continue
        raise AssertionError((name, value))
    assert runtime_settings.validate("retention_session_days", 3.0) == 3
    assert runtime_settings.validate("store_gc_hours", 2) == 2.0


def test_invalid_batch_changes_nothing(client):
    try:
        runtime_settings.update({"retention_session_days": 5, "retention_grant_days": -5})
    except ValueError:
        pass
    assert "retention_session_days" not in runtime_settings._saved


def test_admin_api_and_page(client, monkeypatch):
    admin_login(client, monkeypatch)
    kicked = []
    monkeypatch.setattr(preview, "kick", lambda: kicked.append("preview"))
    r = client.put("/api/admin/runtime-settings", json={"cache_max_bytes": 5 * 1024 ** 3, "preview_enabled": True})
    assert r.status_code == 200
    assert r.json()["cache_max_bytes"]["saved"] == 5 * 1024 ** 3
    assert cache.enabled()
    assert kicked == ["preview"]
    assert client.put("/api/admin/runtime-settings", json={"retention_grant_days": -9}).status_code == 400
    assert client.get("/api/admin/runtime-settings").json()["preview_enabled"]["value"] is True
    page = client.get("/admin/settings")
    assert page.status_code == 200
    assert 'id="r-cache_max_bytes"' in page.text and 'value="5.0"' in page.text


def test_admin_api_requires_admin(client):
    assert client.put("/api/admin/runtime-settings", json={}).status_code in (401, 403)


def test_wait_hours_follows_changes():
    stop = threading.Event()
    runtime_settings._saved["table_refresh_hours"] = 1000.0
    done = []
    thread = threading.Thread(target=lambda: done.append(runtime_settings.wait_hours(stop, "table_refresh_hours")))
    thread.start()
    time.sleep(0.05)
    assert not done
    # 기다리는 중에 주기를 줄이면 바로 끝납니다.
    runtime_settings._saved["table_refresh_hours"] = 1e-6
    thread.join(5)
    assert done == [False]
    # 0이면 켜질 때까지 기다리고, stop이 서면 True
    runtime_settings._saved["table_refresh_hours"] = 0.0
    threading.Timer(0.05, stop.set).start()
    assert runtime_settings.wait_hours(stop, "table_refresh_hours") is True


def test_tables_loop_runs_after_enabled(monkeypatch):
    monkeypatch.setattr(constant, "TABLE_REFRESH_HOURS", 0)
    ran = threading.Event()
    monkeypatch.setattr(tables, "refresh_all", ran.set)
    stop = tables.start()
    assert not ran.wait(0.05)
    runtime_settings._saved["table_refresh_hours"] = 1e-6
    assert ran.wait(5)
    stop.set()
