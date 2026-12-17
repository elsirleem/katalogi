"""The /health dependency check, rate-limited: /health is public, so callers must not be able to
turn it into load on MongoDB (Atlas's free tier allows 100 operations a second, shared with
the pipeline). Each instance pings at most once per `ttl` seconds and reuses the answer.
"""

import threading
import time
from collections.abc import Callable

import structlog

from katalogi.serving.mongo import TitleRepository

log = structlog.get_logger(__name__)

PING_TTL_SECONDS = 10.0


class MongoCheck:
    def __init__(
        self, ttl: float = PING_TTL_SECONDS, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._ttl = ttl
        self._clock = clock
        self._lock = threading.Lock()  # sync routes run in a thread pool
        self._checked_at: float | None = None
        self._ok = False

    def ok(self, repo: TitleRepository) -> bool:
        with self._lock:
            now = self._clock()
            if self._checked_at is None or now - self._checked_at >= self._ttl:
                self._ok = self._ping(repo)
                self._checked_at = now
            return self._ok

    @staticmethod
    def _ping(repo: TitleRepository) -> bool:
        try:
            repo.ping()
        except Exception as exc:
            log.warning("health_check_failed", dependency="mongodb", error=str(exc))
            return False
        return True
