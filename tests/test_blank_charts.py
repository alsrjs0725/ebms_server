"""노트 없는 차트(BLANK 차분): 임포트에서 빼고, 기존 차트는 전수검사 뒤 관리자가 뗍니다."""
import hashlib
import json
import time

import pytest

from ebms_server import admin, db as db_module

from test_auth import client, oauth  # noqa: F401  (fixture 재사용)
from test_import import make_zip, stage, upload  # noqa: F401
from test_quota import admin_login

NOTES = b"#TITLE A\n#WAV01 01.ogg\n#00111:01000100\n"
BLANK = b"#TITLE A [BLANK]\n#WAV01 01.ogg\n#00101:01000100\n#00111:0000\n"


@pytest.fixture
def skip_blank(monkeypatch):
    monkeypatch.setattr(db_module, "SKIP_BLANK_CHARTS", True)


@pytest.mark.parametrize(
    "chart, blank",
    [
        (BLANK, True),
        (b"", True),
        (b"#TITLE X\n#00113:0000\n#00131:01\n#001D1:01\n", True),  # 투명 노트·지뢰만
        (NOTES, False),
        (b"#00251:0101\n", False),  # 롱노트
        (b"  #00129:00AA\r\n", False),  # 2P
        # #RANDOM은 어느 분기에든 노트가 있으면 BLANK가 아닙니다.
        (b"#RANDOM 2\n#IF 1\n#00101:01\n#ENDIF\n#IF 2\n#00111:01\n#ENDIF\n#ENDRANDOM\n", False),
        (json.dumps({"sound_channels": [{"name": "a.wav", "notes": [{"x": 0, "y": 0}]}]}).encode(), True),
        (json.dumps({"sound_channels": [{"name": "a.wav", "notes": [{"x": 3, "y": 0}]}]}).encode(), False),
        (b"{not json", False),
    ],
)
def test_is_blank_chart(chart, blank):
    assert db_module.is_blank_chart(chart) is blank


def test_import_skips_blank_chart(client, monkeypatch, skip_blank):
    admin_login(client, monkeypatch)
    job = upload(client, "a.zip", make_zip({"a.bms": NOTES, "a_blank.bms": BLANK, "01.ogg": b"x"}))
    song = client.get(f"/api/admin/songs/{job['songs'][0]['song_id']}").json()
    assert [c["sha256"] for c in song["charts"]] == [hashlib.sha256(NOTES).hexdigest()]
    assert {f["path"] for f in song["files"]} == {"a.bms", "01.ogg"}


def test_stage_only_blank_is_error(client, monkeypatch, skip_blank):
    admin_login(client, monkeypatch)
    job = stage(client, "b.zip", make_zip({"b_blank.bms": BLANK, "01.ogg": b"x"}))
    assert "BLANK" in job["songs"][0]["error"]
    # 노트 있는 차트와 같이 있으면 BLANK는 차트로 보이지 않고 blank에 적힙니다.
    job = stage(client, "d.zip", make_zip({"d.bms": NOTES, "d_blank.bms": BLANK, "01.ogg": b"x"}))
    unit = client.get(f"/api/admin/import/stages/{job['stage_id']}").json()["items"][0]
    assert [c["path"] for c in unit["charts"]] == ["d.bms"] and unit["blank"] == ["d_blank.bms"]


def scan(client):
    client.post("/api/admin/charts/blank/scan")
    for _ in range(200):
        r = client.get("/api/admin/charts/blank").json()
        if r["state"] != "running":
            return r
        time.sleep(0.05)
    raise AssertionError("scan did not finish")


def test_scan_and_detach_existing(client, monkeypatch):
    """임포트 빼기 전에 들어온 BLANK 차트를 찾아 뗍니다. 차트가 모두 BLANK인 곡은 unuse_empty일 때만 사용 중지합니다."""
    admin_login(client, monkeypatch)
    upload(client, "a.zip", make_zip({"a.bms": NOTES, "a_blank.bms": BLANK, "01.ogg": b"x"}))
    upload(client, "c.zip", make_zip({"c_blank.bms": BLANK.replace(b"A", b"C"), "01.ogg": b"y"}))
    assert client.post("/api/admin/charts/blank/detach", json={"charts": []}).status_code in (200, 409)

    r = scan(client)
    assert r["state"] == "done" and r["songs"] == 2
    found = {(c["song_id"], c["filename"]): c for c in r["charts"]}
    assert set(found) == {(1, "a_blank.bms"), (2, "c_blank.bms")}
    assert not found[(1, "a_blank.bms")]["all_blank"] and found[(2, "c_blank.bms")]["all_blank"]

    ids = [c["chart"] for c in r["charts"]]
    r = client.post("/api/admin/charts/blank/detach", json={"charts": ids + ["0" * 64]}).json()
    assert r["detached"] == [{"song_id": 1, "charts": [found[(1, "a_blank.bms")]["chart"]]}]
    assert r["unused"] == [] and {s.get("song_id") for s in r["skipped"]} == {2, None}
    assert {f["path"] for f in client.get("/api/admin/songs/1").json()["files"]} == {"a.bms", "01.ogg"}

    r = client.post("/api/admin/charts/blank/detach", json={"charts": ids, "unuse_empty": True}).json()
    assert r["unused"] == [2]
    assert client.get("/api/admin/songs/2").status_code == 404
    assert scan(client)["charts"] == []


def test_detach_keep_files(client, monkeypatch):
    """keep_files면 차트만 떼고 곡 zip은 그대로 둡니다."""
    admin_login(client, monkeypatch)
    upload(client, "a.zip", make_zip({"a.bms": NOTES, "a_blank.bms": BLANK, "01.ogg": b"x"}))
    before = client.get("/api/admin/songs/1").json()
    ids = [c["chart"] for c in scan(client)["charts"]]
    r = client.post("/api/admin/charts/blank/detach", json={"charts": ids, "keep_files": True}).json()
    assert r["detached"] == [{"song_id": 1, "charts": ids}]
    after = client.get("/api/admin/songs/1").json()
    assert after["sha256"] == before["sha256"]
    assert [c["sha256"] for c in after["charts"]] == [hashlib.sha256(NOTES).hexdigest()]
    assert scan(client)["charts"] == []
