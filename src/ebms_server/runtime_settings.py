"""관리자 페이지에서 재시작 없이 바꾸는 서버 설정(주기·보관 기간·캐시 한도·기능 켜기/끄기·작업량).

- 값은 setting 테이블(name, value 문자열)에 두고, 메모리에 올려 두고 읽습니다(서버 시작 때 load, 저장 때 갱신).
- 저장한 값이 없으면 같은 뜻의 환경변수(constant의 SPECS[name].constant)를 기본값으로 씁니다. 저장한 값을 지우면(None)
  다시 환경변수 값을 따릅니다.
- 주기 설정(…_hours)은 뒤 스레드가 wait_hours로 기다리며 POLL_SECONDS마다 다시 읽으므로, 바꾸면 늦어도 그만큼 뒤에 반영됩니다.
  0이면 그 작업을 쉬고, 다시 켜면 이어서 돕니다.

할당량·전송 슬롯 같은 사용자 한도는 quota.py(전역 기본값)가 따로 다룹니다.
"""
import logging
import threading
import time
from dataclasses import dataclass

from . import constant, db

logger = logging.getLogger(__name__)

# 주기 설정을 다시 읽는 간격(초)
POLL_SECONDS = 60


@dataclass(frozen=True)
class Spec:
    constant: str  # 기본값을 읽을 constant 속성 이름(환경변수 EBMS_ + 같은 이름에서 옴)
    kind: type  # int, float, bool
    minimum: float = 0
    maximum: float = 2 ** 62


YEAR_HOURS = 24 * 366
SPECS: dict[str, Spec] = {
    # 반복 작업 주기(시간). 0이면 쉽니다.
    "table_refresh_hours": Spec("TABLE_REFRESH_HOURS", float, 0, 10 * YEAR_HOURS),
    "gingerrush_refresh_hours": Spec("GINGERRUSH_REFRESH_HOURS", float, 0, 10 * YEAR_HOURS),
    "db_export_hours": Spec("DB_EXPORT_HOURS", float, 0, 10 * YEAR_HOURS),
    "store_gc_hours": Spec("STORE_GC_HOURS", float, 0, 10 * YEAR_HOURS),
    "retention_interval_hours": Spec("RETENTION_INTERVAL_HOURS", float, 0, 10 * YEAR_HOURS),
    # 개인정보 보유기간(docs/privacy.md). 바꾸면 처리방침 문구도 맞춰야 합니다.
    "retention_session_days": Spec("RETENTION_SESSION_DAYS", int, 0, 36500),
    "retention_grant_days": Spec("RETENTION_GRANT_DAYS", int, -1, 36500),
    "retention_pre_usage_months": Spec("RETENTION_PRE_USAGE_MONTHS", int, 0, 1200),
    "retention_download_log_days": Spec("RETENTION_DOWNLOAD_LOG_DAYS", int, 0, 36500),
    "retention_inactive_user_days": Spec("RETENTION_INACTIVE_USER_DAYS", int, 0, 36500),
    # 임포트 캐시 한도(바이트). 0이면 끕니다.
    "cache_max_bytes": Spec("CACHE_MAX_BYTES", int),
    # 기능 켜기/끄기
    "preview_enabled": Spec("PREVIEW_ENABLED", bool),
    "pre_rebalance_enabled": Spec("PRE_REBALANCE_ENABLED", bool),
    "import_by_folder": Spec("IMPORT_BY_FOLDER", bool),
    # 뒤 작업 한 번에 처리할 양(바이트)과 쉬는 시간(초)
    "pre_rebalance_bytes": Spec("PRE_REBALANCE_BYTES", int, 1),
    "pre_rebalance_pause_seconds": Spec("PRE_REBALANCE_PAUSE_SECONDS", float, 0, 86400),
    "chart_pack_bytes": Spec("CHART_PACK_BYTES", int, 1),
    "chart_pack_pause_seconds": Spec("CHART_PACK_PAUSE_SECONDS", float, 0, 86400),
}

_lock = threading.Lock()
# 관리자가 저장한 값(name → 값). 없는 이름은 환경변수 기본값을 씁니다.
_saved: dict[str, int | float | bool] = {}


def default(name: str):
    """환경변수(constant)에서 온 기본값. 테스트에서 constant를 바꾸면 그 값을 따릅니다."""
    return getattr(constant, SPECS[name].constant)


def get(name: str):
    """지금 쓸 값: 관리자가 저장한 값, 없으면 환경변수 기본값."""
    with _lock:
        if name in _saved:
            return _saved[name]
    return default(name)


def _parse(name: str, text: str):
    kind = SPECS[name].kind
    if kind is bool:
        return text not in ("0", "false", "no", "")
    return kind(text)


def _format(value) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    return repr(value)


def validate(name: str, value):
    """값을 검사해 정규화한 값을 반환합니다. 틀리면 ValueError."""
    spec = SPECS.get(name)
    if spec is None:
        raise ValueError(f"unknown setting: {name}")
    if spec.kind is bool:
        if not isinstance(value, bool):
            raise ValueError(f"{name} must be true or false")
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    if spec.kind is int:
        if isinstance(value, float):
            if not value.is_integer():
                raise ValueError(f"{name} must be an integer")
            value = int(value)
    else:
        value = float(value)
    if not spec.minimum <= value <= spec.maximum:
        raise ValueError(f"{name} must be between {spec.minimum:g} and {spec.maximum:g}")
    return value


def load() -> None:
    """setting 테이블에서 저장한 값을 읽어 메모리에 올립니다(서버 시작 때)."""
    saved = {}
    with db.connect() as con, con.cursor() as cur:
        cur.execute(f"SELECT name, value FROM setting WHERE name IN ({', '.join(['%s'] * len(SPECS))})", tuple(SPECS))
        for name, text in cur.fetchall():
            try:
                saved[name] = validate(name, _parse(name, text))
            except ValueError:
                logger.warning(f"ignored invalid saved setting {name}={text!r}")
    with _lock:
        _saved.clear()
        _saved.update(saved)


def update(values: dict) -> dict:
    """설정을 일괄로 저장합니다. 값이 None이면 저장한 값을 지워 환경변수 기본값을 따르게 합니다.
    하나라도 틀리면 아무것도 바꾸지 않고 ValueError. 바뀐 뒤의 snapshot()을 반환합니다."""
    checked = {name: None if value is None else validate(name, value) for name, value in values.items()}
    with db.connect() as con, con.cursor() as cur:
        try:
            for name, value in checked.items():
                cur.execute("DELETE FROM setting WHERE name = %s", (name,))
                if value is not None:
                    cur.execute("INSERT INTO setting (name, value) VALUES (%s, %s)", (name, _format(value)))
            con.commit()
        except Exception:
            con.rollback()
            raise
    with _lock:
        for name, value in checked.items():
            if value is None:
                _saved.pop(name, None)
            else:
                _saved[name] = value
    return snapshot()


def snapshot() -> dict[str, dict]:
    """관리자 화면용: 이름별 지금 값(value), 저장한 값(saved, 없으면 None), 환경변수 기본값(default)."""
    with _lock:
        saved = dict(_saved)
    return {
        name: {"value": saved.get(name, default(name)), "saved": saved.get(name), "default": default(name)}
        for name in SPECS
    }


def wait_hours(stop: threading.Event, name: str) -> bool:
    """주기 설정 name(시간)만큼 기다립니다. stop이 서면 True, 기다림이 끝나면 False.
    POLL_SECONDS마다 값을 다시 읽어, 기다리는 동안 바뀐 주기도 기다리기 시작한 때부터 셉니다. 0 이하이면 켜질 때까지 기다립니다."""
    started = time.monotonic()
    while True:
        hours = get(name)
        if hours > 0:
            left = started + hours * 3600 - time.monotonic()
            if left <= 0:
                return False
            step = min(left, POLL_SECONDS)
        else:
            step = POLL_SECONDS
        if stop.wait(step):
            return True
