"""DB 파일 내보내기. 클라이언트가 서버 없이 파일만으로 동기화(사전 다운로드)할 수 있게, 서버가 내려주는 데이터를
폴더 하나(EBMS_DB_EXPORT_DIR)에 씁니다. 관리자가 이 폴더를 그대로 배포합니다(토렌트·pixeldrain 등).

```text
<EBMS_DB_EXPORT_DIR>/
  ebms-db.json                          목차(아래). 마지막에 바꿔 씁니다(이걸 읽는 쪽은 늘 완성된 판을 봅니다)
  chart/chart_00001.<sha256 앞 16자>.zip    차트 청크(/api/pre/chart/{id}와 같은 바이트)
  pre/pre_00001.<sha256 앞 16자>.zip        사전 청크(/api/pre/asset/{id})
  manifest/manifest_00001.<sha256 앞 16자>.json.gz  매니페스트 청크(/api/pre/manifest/{id}, gzip, 해시는 푼 JSON의 sha256)
  charts.<sha256 앞 16자>.json.gz        [[차트 sha256, md5, 곡 id, 곡 zip 크기], ...] (사용자 난이도표를 로컬에서 맞출 때)
```

파일 이름에 해시가 들어 있어 바뀐 청크만 새로 쓰고, 목차가 더 가리키지 않는 옛 파일은 목차를 쓴 뒤 지웁니다.
청크는 저장소 파일을 하드 링크(같은 파일시스템이 아니면 복사)합니다.

목차(ebms-db.json, format 1):
  format, api, created_at, server{name, url}, chart_layout("pre"|"legacy"),
  chart/pre/manifest: {청크 id: {sha256, size, file}}, charts: {sha256, size, file},
  tables: /api/pre/tables의 tables, chunks: 사전 청크별 난이도표 id, song_chunks: {곡 id: 사전 청크},
  sources: {곡 id: [{name, size, url}]} (gingerrush pixeldrain 패키지, /api/play/song/{id}/source와 같은 순서),
  tickets: {max_tickets, refill_seconds, grant_seconds} (서버 연결 없이 받을 때 클라이언트가 쓰는 전역 티켓 규칙)
"""
import gzip
import hashlib
import json
import logging
import os
import pathlib
import shutil
import threading
import time
from collections import defaultdict

from . import constant, db, quota, runtime_settings, store

logger = logging.getLogger(__name__)

FORMAT = 1
INDEX_NAME = "ebms-db.json"
MAX_ERROR_LENGTH = 500

_lock = threading.Lock()
# 관리자 화면용 상태(이번 실행 기준)
status: dict = {"state": "idle", "started_at": None, "finished_at": None, "error": None, "bytes": None}


def _name(prefix: str, chunk_id: int, sha256: str, ext: str) -> str:
    return f"{prefix}_{chunk_id:05d}.{sha256[:16]}{ext}"


def _place(src: pathlib.Path, dest: pathlib.Path) -> None:
    """저장소 파일을 dest에 둡니다. 이미 있으면(같은 해시 이름) 그대로 둡니다."""
    if dest.exists():
        return
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.unlink(missing_ok=True)
    try:
        os.link(src, tmp)
    except OSError:
        shutil.copyfile(src, tmp)
    os.replace(tmp, dest)


def _write(dest: pathlib.Path, data: bytes) -> None:
    if dest.exists():
        return
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, dest)


def _store_files(cur, table: str) -> dict[int, tuple[str, int, str]]:
    cur.execute(f"SELECT id, sha256, size, path FROM {table} ORDER BY id")
    return {row[0]: (row[1], row[2], row[3]) for row in cur.fetchall()}


def all_sources() -> dict[int, list[dict]]:
    """곡마다 gingerrush.sources와 같은 규칙(겹치는 차트 많은 순, 같으면 작은 순, 최대 GINGERRUSH_MAX_SOURCES개)."""
    with db.connect() as con, con.cursor() as cur:
        cur.execute(
            "SELECT c.song_id, p.id, p.file_name, p.size, p.url, COUNT(*) AS n"
            " FROM chart c JOIN gingerrush_chart g ON g.sha256 = c.id"
            " JOIN gingerrush_package p ON p.id = g.package_id"
            " WHERE c.song_id IS NOT NULL GROUP BY c.song_id, p.id, p.file_name, p.size, p.url"
        )
        rows = cur.fetchall()
    by_song: dict[int, list] = defaultdict(list)
    for song_id, pid, name, size, url, n in rows:
        by_song[song_id].append((-n, size, pid, name, url))
    return {
        song_id: [{"name": name, "size": size, "url": url} for _, size, _, name, url in sorted(c)[: constant.GINGERRUSH_MAX_SOURCES]]
        for song_id, c in sorted(by_song.items())
    }


def _chart_rows(cur) -> bytes:
    cur.execute(
        "SELECT c.id, c.md5, c.song_id, s.size FROM chart c JOIN song s ON s.id = c.song_id ORDER BY c.id"
    )
    rows = [[r[0], r[1], r[2], r[3]] for r in cur.fetchall()]
    return json.dumps(rows, separators=(",", ":")).encode()


def export(dest: pathlib.Path | None = None) -> dict:
    """dest(기본 EBMS_DB_EXPORT_DIR)에 지금 DB를 씁니다. 목차를 반환합니다."""
    dest = pathlib.Path(dest or constant.DB_EXPORT_DIR)
    for sub in ("chart", "pre", "manifest"):
        (dest / sub).mkdir(parents=True, exist_ok=True)
    database = db.Database()
    index: dict = {
        "format": FORMAT,
        "api": constant.API_VERSION,
        "created_at": int(time.time()),
        "server": {"name": constant.DB_EXPORT_SERVER_NAME, "url": constant.PUBLIC_URL},
        "chart_layout": database.chart_layout(),
    }
    with db.connect() as con, con.cursor() as cur:
        chart_table = database._served_chart_table(cur)
        stores = {"chart": _store_files(cur, chart_table), "pre": _store_files(cur, "pre_chunk")}
        charts = _chart_rows(cur)
        cur.execute("SELECT id, sha256, data FROM manifest_chunk ORDER BY id")
        manifests = cur.fetchall()
        settings = quota.get_settings(cur)

    for kind, files in stores.items():
        out = {}
        for chunk_id, (sha256, size, path) in files.items():
            name = _name(kind, chunk_id, sha256, ".zip")
            src = pathlib.Path(store.full_path(path))
            try:
                _place(src, dest / kind / name)
            except FileNotFoundError:
                # 내보내는 사이 새 판으로 바뀌어 지워졌습니다. 다음 내보내기에 들어갑니다.
                logger.warning(f"db export: {kind} chunk {chunk_id} file vanished, skipped")
                continue
            out[str(chunk_id)] = {"sha256": sha256, "size": size, "file": f"{kind}/{name}"}
        index[kind] = out

    index["manifest"] = {}
    for chunk_id, sha256, data in manifests:
        name = _name("manifest", chunk_id, sha256, ".json.gz")
        _write(dest / "manifest" / name, data)
        index["manifest"][str(chunk_id)] = {"sha256": sha256, "size": len(data), "file": f"manifest/{name}"}

    charts_sha = hashlib.sha256(charts).hexdigest()
    charts_name = f"charts.{charts_sha[:16]}.json.gz"
    _write(dest / charts_name, gzip.compress(charts, mtime=0))
    index["charts"] = {"sha256": charts_sha, "size": len(charts), "file": charts_name}

    from . import tables  # tables가 admin을 거쳐 이 모듈을 씁니다

    pre_tables = tables.pre_tables_body()
    index["tables"] = pre_tables["tables"]
    index["chunks"] = {str(k): v for k, v in pre_tables["chunks"].items()}
    with db.connect() as con, con.cursor() as cur:
        cur.execute("SELECT id, pre_chunk FROM song WHERE pre_chunk IS NOT NULL ORDER BY id")
        index["song_chunks"] = {str(k): v for k, v in cur.fetchall()}
    index["sources"] = {str(k): v for k, v in all_sources().items()}
    index["tickets"] = {k: settings[k] for k in ("max_tickets", "refill_seconds", "grant_seconds")}

    body = json.dumps(index, ensure_ascii=False, separators=(",", ":")).encode()
    tmp = dest / (INDEX_NAME + ".tmp")
    tmp.write_bytes(body)
    os.replace(tmp, dest / INDEX_NAME)
    _tidy(dest, index)
    return index


def _tidy(dest: pathlib.Path, index: dict) -> None:
    """목차가 가리키지 않는 옛 파일을 지웁니다."""
    keep = {index["charts"]["file"]}
    for kind in ("chart", "pre", "manifest"):
        keep.update(c["file"] for c in index[kind].values())
    for sub in ("chart", "pre", "manifest"):
        for path in (dest / sub).iterdir():
            if f"{sub}/{path.name}" not in keep and path.is_file():
                path.unlink(missing_ok=True)
    for path in dest.glob("charts.*.json.gz"):
        if path.name not in keep:
            path.unlink(missing_ok=True)


def size_of(index: dict) -> int:
    total = index["charts"]["size"]
    for kind in ("chart", "pre", "manifest"):
        total += sum(c["size"] for c in index[kind].values())
    return total


def _run() -> None:
    try:
        index = export()
        result = {"state": "done", "error": None, "bytes": size_of(index)}
        logger.info(f"db exported to {constant.DB_EXPORT_DIR}: {result['bytes']} bytes")
    except Exception as e:
        logger.exception("db export failed")
        result = {"state": "failed", "error": str(e)[:MAX_ERROR_LENGTH]}
    with _lock:
        status.update(result, finished_at=int(time.time()))


def kick() -> bool:
    """내보내기를 백그라운드로 시작합니다. 이미 도는 중이면 False."""
    with _lock:
        if status["state"] == "running":
            return False
        status.update(state="running", started_at=int(time.time()), finished_at=None, error=None)
    threading.Thread(target=_run, name="db_export", daemon=True).start()
    return True


def summary() -> dict:
    with _lock:
        current = dict(status)
    return {**current, "dir": str(constant.DB_EXPORT_DIR), "export_hours": runtime_settings.get("db_export_hours")}


def start() -> threading.Event:
    """관리자 설정 db_export_hours(기본 EBMS_DB_EXPORT_HOURS)마다 내보냅니다. 0이면 쉽니다."""
    stop = threading.Event()

    def loop():
        while not runtime_settings.wait_hours(stop, "db_export_hours"):
            _run_if_idle()

    threading.Thread(target=loop, name="db_export_loop", daemon=True).start()
    return stop


def _run_if_idle() -> None:
    with _lock:
        if status["state"] == "running":
            return
        status.update(state="running", started_at=int(time.time()), finished_at=None, error=None)
    _run()
