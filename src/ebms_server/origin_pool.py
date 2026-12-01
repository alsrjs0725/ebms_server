"""홈서버에서 곡 zip을 내보내는 연결 풀(서버 측 트래픽 조절).

프록시(VM) 캐시에 없는 곡은 홈서버가 보내야 하므로(프록시 캐시 채우기 또는 직접), 홈서버 회선을 동시에 쓰는
곡 수를 슬롯으로 나눠 경로를 정합니다(gingerrush.py의 `/api/play/song/{id}/source`).

슬롯 수는 관리자 페이지 전역 기본값(setting 테이블 origin_slots·origin_no_quota_slots)에서 바꾸며 저장하면 바로
반영됩니다. 환경변수 EBMS_ORIGIN_SLOTS·EBMS_ORIGIN_NO_QUOTA_SLOTS는 저장한 값이 없을 때의 기본값입니다.

- 일반 슬롯 ORIGIN_SLOTS개(기본 2): pixeldrain 할당량과 관계없이 누구나 씁니다.
- 할당량 없는 사람 전용 슬롯 ORIGIN_NO_QUOTA_SLOTS개(기본 2): pixeldrain 할당량이 없거나 받을 패키지가 없는
  사람(서버 말고는 받을 곳이 없는 사람)이 먼저 차지하고, 다 차면 일반 슬롯을 씁니다.

판정(클라이언트가 알린 모드)
1. 캐시에 있으면 프록시가 답하므로 여기 오지 않습니다(항상 서버, 풀과 무관).
2. QUOTA(할당량이 있는 사람): 일반 슬롯이 비었으면 서버, 아니면 pixeldrain.
3. NO_QUOTA_MODE(할당량이 없는 사람): 전용 → 일반 순으로 슬롯을 잡고, 다 차 있어도 서버에서 받습니다(다른 곳이 없음).
4. DISABLED(pixeldrain을 끈 사람): 일반 슬롯만 씁니다. 다 차 있으면 받지 못합니다(busy).

슬롯은 판정 때 잡아 두고(PENDING_SECONDS 안에 전송이 시작되지 않으면 풀림), 그 곡 zip을 실제로 보내는 동안
(프록시의 캐시 채우기 또는 직접 다운로드) 유지하다 다 보내면 풉니다. 같은 곡은 슬롯 하나를 같이 씁니다(프록시가
같은 곡을 한 번만 채움). 서버 프로세스 하나(fastapi run 기본) 안의 메모리 상태입니다.
"""
import threading
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass

from . import constant

GENERAL = "general"
NO_QUOTA = "no_quota"
# 슬롯이 다 찬 상태에서 할당량 없는 사람이 받는 경우(슬롯을 차지하지 않음)
OVER = "over"

# 클라이언트가 알리는 모드(X-Ebms-Pixeldrain-Quota 1/0/off)
QUOTA = "quota"
NO_QUOTA_MODE = "no_quota"
DISABLED = "disabled"

# 판정 뒤 전송이 시작되기를 기다리는 시간(초)
PENDING_SECONDS = 60
# 전송 중인 슬롯도 이보다 오래되면 풉니다(끊긴 연결을 놓친 경우 대비)
MAX_STREAM_SECONDS = 3 * 3600


@dataclass
class Lease:
    kind: str
    expires_at: float
    started_at: float | None = None
    streams: int = 0


class Pool:
    def __init__(self, general: int, no_quota: int, clock=time.monotonic):
        self.general = general
        self.no_quota = no_quota
        self._clock = clock
        self._lock = threading.Lock()
        self._leases: dict[int, Lease] = {}

    def resize(self, general: int, no_quota: int) -> None:
        """슬롯 수를 바꿉니다. 이미 잡힌 슬롯은 그대로 두고 새 판정부터 적용합니다."""
        with self._lock:
            self.general = general
            self.no_quota = no_quota

    def _cleanup(self, now: float) -> None:
        for song_id, lease in list(self._leases.items()):
            idle = lease.streams == 0 and lease.expires_at <= now
            stale = lease.started_at is not None and now - lease.started_at > MAX_STREAM_SECONDS
            if idle or stale:
                del self._leases[song_id]

    def _used(self, kind: str) -> int:
        return sum(1 for lease in self._leases.values() if lease.kind == kind)

    def _pick(self, mode: str) -> str | None:
        """빈 슬롯 종류. 할당량이 있거나 pixeldrain을 끈 사람은 일반만, 할당량 없는 사람은 전용 → 일반 → OVER."""
        if mode == NO_QUOTA_MODE and self._used(NO_QUOTA) < self.no_quota:
            return NO_QUOTA
        if self._used(GENERAL) < self.general:
            return GENERAL
        return OVER if mode == NO_QUOTA_MODE else None

    def acquire(self, song_id: int, mode: str) -> str | None:
        """곡을 서버에서 받을 슬롯을 잡습니다. 잡은 종류, 일반 슬롯을 잡지 못하면 None
        (QUOTA는 pixeldrain으로, DISABLED는 busy)."""
        now = self._clock()
        with self._lock:
            self._cleanup(now)
            lease = self._leases.get(song_id)
            if lease is not None:
                # 같은 곡을 이미 보내는(보낼) 중이면 같이 씁니다.
                lease.expires_at = max(lease.expires_at, now + PENDING_SECONDS)
                return lease.kind
            kind = self._pick(mode)
            if kind is not None:
                self._leases[song_id] = Lease(kind, now + PENDING_SECONDS)
            return kind

    def started(self, song_id: int) -> None:
        """곡 zip 전송 시작. 판정 없이 온 전송(옛 클라이언트 등)은 할당량 없는 사람처럼 슬롯을 잡습니다."""
        now = self._clock()
        with self._lock:
            self._cleanup(now)
            lease = self._leases.get(song_id)
            if lease is None:
                lease = self._leases[song_id] = Lease(self._pick(NO_QUOTA_MODE) or OVER, now)
            lease.streams += 1
            if lease.started_at is None:
                lease.started_at = now

    def finished(self, song_id: int) -> None:
        with self._lock:
            lease = self._leases.get(song_id)
            if lease is None:
                return
            lease.streams -= 1
            if lease.streams <= 0:
                del self._leases[song_id]

    def snapshot(self) -> dict:
        now = self._clock()
        with self._lock:
            self._cleanup(now)
            return {
                "general": {"used": self._used(GENERAL), "size": self.general},
                "no_quota": {"used": self._used(NO_QUOTA), "size": self.no_quota},
                "over": self._used(OVER),
            }

    async def track(self, song_id: int, body: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
        """곡 zip 본문을 보내는 동안 슬롯을 잡고 있다가 끝나거나 끊기면 풉니다."""
        self.started(song_id)
        try:
            async for chunk in body:
                yield chunk
        finally:
            self.finished(song_id)
            close = getattr(body, "aclose", None)
            if close is not None:
                await close()


pool = Pool(constant.ORIGIN_SLOTS, constant.ORIGIN_NO_QUOTA_SLOTS)


def apply_settings(settings: dict) -> None:
    """관리자 전역 설정(setting 테이블)의 슬롯 수를 풀에 반영합니다(서버 시작·설정 저장 때)."""
    pool.resize(settings["origin_slots"], settings["origin_no_quota_slots"])
