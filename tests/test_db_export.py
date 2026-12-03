"""DB 파일 내보내기(db_export.py) 테스트. 클라이언트가 서버 없이 같은 바이트로 동기화할 수 있어야 합니다."""
import gzip
import hashlib
import json

from ebms_server import constant, db_export, gingerrush

from test_auth import client, oauth  # noqa: F401  (fixture 재사용)
from test_client_auth import client_login
from test_gingerrush import fake_api, package, song_charts
from test_quota import add_songs, admin_login, bearer


def test_export_matches_api(tmp_path, client, monkeypatch):
    key, _ = client_login(client, monkeypatch)
    add_songs(tmp_path, 2)
    post, _ = fake_api([[package(12, song_charts(2), size=50)]])
    gingerrush.refresh(post, sleep=lambda s: None)
    out = tmp_path / "export"

    index = db_export.export(out)
    saved = json.loads((out / db_export.INDEX_NAME).read_text())
    assert saved == index
    assert index["format"] == db_export.FORMAT and index["api"] == constant.API_VERSION

    # 청크·매니페스트 바이트와 해시가 API와 같음
    for kind, path, hash_path in (
        ("chart", "/api/pre/chart/{}", "/api/pre/charthash"),
        ("pre", "/api/pre/asset/{}", "/api/pre/assethash"),
    ):
        hashes = client.get(hash_path, headers=bearer(key)).json()
        assert {k: v["sha256"] for k, v in index[kind].items()} == hashes
        for chunk_id, entry in index[kind].items():
            data = (out / entry["file"]).read_bytes()
            assert hashlib.sha256(data).hexdigest() == entry["sha256"] == hashes[chunk_id]
            assert data == client.get(path.format(chunk_id), headers=bearer(key)).content
    hashes = client.get("/api/pre/manifest/hash", headers=bearer(key)).json()
    for chunk_id, entry in index["manifest"].items():
        body = gzip.decompress((out / entry["file"]).read_bytes())
        assert hashlib.sha256(body).hexdigest() == hashes[chunk_id] == entry["sha256"]

    tables = client.get("/api/pre/tables", headers=bearer(key)).json()
    assert index["tables"] == tables["tables"] and index["chunks"] == tables["chunks"]
    assert index["chart_layout"] == tables["chart_layout"]
    assert set(index["song_chunks"]) == {"1", "2"}
    assert index["sources"] == {"2": [{"name": "p12.7z", "size": 50, "url": "https://pixeldrain.net/api/filesystem/x/p12.7z"}]}
    assert index["tickets"] == {k: constant.DEFAULT_SETTINGS[k] for k in ("max_tickets", "refill_seconds", "grant_seconds")}

    charts = json.loads(gzip.decompress((out / index["charts"]["file"]).read_bytes()))
    assert {r[0] for r in charts} == set(song_charts(1) + song_charts(2))
    assert all(len(r[1]) == 32 and r[2] in (1, 2) and r[3] > 0 for r in charts)


def test_reexport_keeps_files_and_drops_old(tmp_path, client, monkeypatch):
    add_songs(tmp_path, 1)
    out = tmp_path / "export"
    first = db_export.export(out)
    files = {e["file"]: (out / e["file"]).stat().st_mtime_ns for e in first["pre"].values()}
    stale = out / "pre" / "pre_00099.0000000000000000.zip"
    stale.write_bytes(b"old")
    second = db_export.export(out)
    assert {e["file"] for e in second["pre"].values()} == set(files)
    for name, mtime in files.items():
        assert (out / name).stat().st_mtime_ns == mtime
    assert not stale.exists()


def test_admin_export(client, monkeypatch, tmp_path):
    monkeypatch.setattr(constant, "DB_EXPORT_DIR", tmp_path / "export")
    assert client.post("/api/admin/db_export").status_code in (401, 403)
    admin_login(client, monkeypatch)
    r = client.post("/api/admin/db_export")
    assert r.status_code == 200 and r.json()["dir"] == str(tmp_path / "export")
    for _ in range(100):
        if client.get("/api/admin/db_export").json()["state"] != "running":
            break
        import time
        time.sleep(0.05)
    assert client.get("/api/admin/db_export").json()["state"] == "done"
    assert (tmp_path / "export" / db_export.INDEX_NAME).exists()
    assert "DB 파일 내보내기" in client.get("/admin/tables").text
