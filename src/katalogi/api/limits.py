"""Per-caller request limits (ADR-0011). The API is public, so one caller can't use up the
database's capacity or the semantic-search quota for everyone else.

Each caller (by IP address) has a token bucket per limit: `per_minute` tokens, refilled
evenly over a minute, so short bursts are fine and a steady flood is cut to the rate. Over
the limit, the request gets 429 with Retry-After, before any auth or query runs.

The counters live in each instance's memory: with at most `api_max_instances` instances, a
caller spread across all of them gets at most that many times the limit. That bounds the
load without a shared store; the budget kill switch (katalogi.budget_guard) is the backstop.
"""

import math
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

import structlog
from fastapi import Request, Response
from starlette.middleware.base import RequestResponseEndpoint

from katalogi.api.errors import error_response

log = structlog.get_logger("katalogi.api")

MAX_CALLERS = 10_000  # buckets kept per limit; the least recently seen are dropped


@dataclass(frozen=True)
class Limit:
    name: str
    per_minute: int
    paths: tuple[str, ...] = ()  # path prefixes it applies to; empty: every request

    def applies_to(self, path: str) -> bool:
        return not self.paths or path.startswith(self.paths)


class TokenBuckets:
    """Token buckets per key, at most `max_keys` of them. Thread-safe."""

    def __init__(
        self,
        per_minute: int,
        max_keys: int = MAX_CALLERS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._capacity = float(per_minute)
        self._per_second = per_minute / 60
        self._max_keys = max_keys
        self._clock = clock
        self._buckets: OrderedDict[str, tuple[float, float]] = OrderedDict()  # tokens, at
        self._lock = threading.Lock()

    def take(self, key: str) -> float:
        """Take a token for `key`. Returns 0 if allowed, else the seconds until one is free."""
        now = self._clock()
        with self._lock:
            tokens, at = self._buckets.pop(key, (self._capacity, now))
            tokens = min(self._capacity, tokens + (now - at) * self._per_second)
            wait = 0.0 if tokens >= 1 else (1 - tokens) / self._per_second
            self._buckets[key] = (tokens - 1 if wait == 0 else tokens, now)
            while len(self._buckets) > self._max_keys:
                self._buckets.popitem(last=False)
            return wait


def client_ip(request: Request) -> str:
    """The caller's address. Cloud Run's front end appends it to X-Forwarded-For; anything
    to its left was sent by the caller and can't be trusted. Locally there's no header."""
    hops = [hop.strip() for hop in request.headers.get("x-forwarded-for", "").split(",")]
    if hops[-1]:
        return hops[-1]
    return request.client.host if request.client else "unknown"


class RateLimiter:
    def __init__(self, limits: list[Limit], clock: Callable[[], float] = time.monotonic) -> None:
        self._limits = [(limit, TokenBuckets(limit.per_minute, clock=clock)) for limit in limits]

    async def __call__(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        caller = client_ip(request)
        path = request.url.path
        for limit, buckets in self._limits:
            if not limit.applies_to(path):
                continue
            wait = buckets.take(caller)
            if wait:
                log.warning("rate_limited", limit=limit.name, client=caller, path=path)
                return error_response(
                    request,
                    429,
                    f"Too many requests: at most {limit.per_minute} a minute"
                    + (" for this endpoint" if limit.paths else ""),
                    headers={"Retry-After": str(math.ceil(wait))},
                )
        return await call_next(request)


def limits(per_minute: int, search_per_minute: int) -> list[Limit]:
    """The API's limits; 0 turns one off."""
    configured = [
        Limit("requests", per_minute),
        Limit("semantic_search", search_per_minute, paths=("/search/",)),
    ]
    return [limit for limit in configured if limit.per_minute > 0]
