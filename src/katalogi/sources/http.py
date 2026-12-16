"""Shared HTTP helpers for the source clients: rate limiting and retry policy."""

import threading
import time
from collections.abc import Callable
from email.utils import parsedate_to_datetime

import httpx
import structlog
import tenacity

log = structlog.get_logger(__name__)

Sleep = Callable[[float], None]

MAX_RETRY_AFTER_SECONDS = 60.0


class RateLimiter:
    """Spaces calls at least ``1 / per_second`` apart, shared safely across threads."""

    def __init__(
        self,
        per_second: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Sleep = time.sleep,
    ) -> None:
        if per_second <= 0:
            raise ValueError("per_second must be positive")
        self._interval = 1.0 / per_second
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._next_slot = 0.0

    def acquire(self) -> None:
        with self._lock:
            now = self._clock()
            slot = max(now, self._next_slot)
            self._next_slot = slot + self._interval
        if (wait := slot - now) > 0:
            self._sleep(wait)


class RetryableStatusError(Exception):
    """A 429 or 5xx response worth retrying."""

    def __init__(self, response: httpx.Response) -> None:
        super().__init__(f"HTTP {response.status_code} from {response.request.url}")
        self.status_code = response.status_code
        self.retry_after = _parse_retry_after(response.headers.get("Retry-After"))


def raise_for_retryable(response: httpx.Response) -> None:
    if response.status_code == 429 or response.status_code >= 500:
        raise RetryableStatusError(response)


def _parse_retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
    except (TypeError, ValueError):
        return None


def _wait(backoff: tenacity.wait.wait_base) -> Callable[[tenacity.RetryCallState], float]:
    """Honour Retry-After when the server sends it, else exponential backoff with jitter."""

    def wait(state: tenacity.RetryCallState) -> float:
        exc = state.outcome.exception() if state.outcome else None
        if isinstance(exc, RetryableStatusError) and exc.retry_after is not None:
            return min(exc.retry_after, MAX_RETRY_AFTER_SECONDS)
        return backoff(state)

    return wait


def _log_retry(state: tenacity.RetryCallState) -> None:
    exc = state.outcome.exception() if state.outcome else None
    log.warning("http_retry", attempt=state.attempt_number, error=str(exc))


def retrying(*, max_attempts: int = 5, sleep: Sleep = time.sleep) -> tenacity.Retrying:
    return tenacity.Retrying(
        retry=tenacity.retry_if_exception_type((httpx.TransportError, RetryableStatusError)),
        wait=_wait(tenacity.wait_exponential_jitter(initial=1, max=30)),
        stop=tenacity.stop_after_attempt(max_attempts),
        sleep=sleep,
        before_sleep=_log_retry,
        reraise=True,
    )
