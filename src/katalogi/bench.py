"""bench: how fast the API answers id lookups (the brief's target: p95 under 200 ms).

Each lookup is timed twice: by the client, end to end, and by the app itself (its
Server-Timing header), so network time and app time can be told apart. The first request is
reported on its own: if the service had scaled to zero, it includes a cold start.

The API limits each caller's requests a minute (ADR-0011). Over the limit, the bench waits
as the API asks and doesn't count the wait, so a full run takes a few minutes.

    KATALOGI_API_URL=https://... KATALOGI_API_KEY=... katalogi bench
"""

import math
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass

import httpx
import structlog

log = structlog.get_logger(__name__)

_SERVER_TIMING = re.compile(r"\bapp;dur=([\d.]+)")
WARMUP = 20


@dataclass(frozen=True)
class Sample:
    client_ms: float
    app_ms: float | None


def percentile(values: Sequence[float], p: float) -> float:
    """Nearest-rank percentile: the smallest value at least p% of the values are under."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)]


def timed_get(
    client: httpx.Client, path: str, sleep: Callable[[float], None] = time.sleep
) -> Sample:
    while True:
        start = time.perf_counter()
        response = client.get(path)
        client_ms = (time.perf_counter() - start) * 1000
        if response.status_code != 429:
            break
        sleep(float(response.headers.get("Retry-After", "1")))  # the rate limit: wait, retry
    response.raise_for_status()
    match = _SERVER_TIMING.search(response.headers.get("Server-Timing", ""))
    return Sample(client_ms, float(match.group(1)) if match else None)


def lookup_paths(client: httpx.Client, count: int) -> list[str]:
    """Id lookups for real titles: by katalogi_id and by IMDb id, alternating."""
    paths: list[str] = []
    cursor: str | None = None
    while len(paths) < count:
        params: dict[str, str | int] = {"limit": 100} | ({"cursor": cursor} if cursor else {})
        page = client.get("/titles", params=params).raise_for_status().json()
        for title in page["items"]:
            paths.append(f"/titles/{title['katalogi_id']}")
            if imdb := title["ids"]["imdb"]:
                paths.append(f"/titles/by-external/imdb/{imdb}")
        if not (cursor := page["next_cursor"]):
            break
    return paths[:count]


def summary(values: Sequence[float]) -> dict[str, float]:
    return {f"p{p}": round(percentile(values, p), 1) for p in (50, 95, 99)} | {
        "max": round(max(values), 1)
    }


@dataclass(frozen=True)
class Report:
    lookups: int
    first_request_ms: float
    client_ms: dict[str, float]
    app_ms: dict[str, float] | None  # None if the API sent no Server-Timing


def run(url: str, api_key: str, requests: int) -> Report:
    headers = {"X-API-Key": api_key, "User-Agent": "katalogi-bench"}
    with httpx.Client(base_url=url, headers=headers, timeout=30) as client:
        first = timed_get(client, "/health")
        paths = lookup_paths(client, requests)
        for path in paths[:WARMUP]:  # warm the connection pool and the app's code paths
            timed_get(client, path)
        samples = [timed_get(client, path) for path in paths]
    app_times = [s.app_ms for s in samples if s.app_ms is not None]
    return Report(
        lookups=len(samples),
        first_request_ms=round(first.client_ms, 1),
        client_ms=summary([s.client_ms for s in samples]),
        app_ms=summary(app_times) if app_times else None,
    )


def main(url: str, api_key: str, requests: int, target_p95_ms: float = 200) -> int:
    report = run(url, api_key, requests)
    met = report.client_ms["p95"] < target_p95_ms
    log.info("bench_finished", url=url, target_p95_ms=target_p95_ms, met=met, **asdict(report))
    return 0 if met else 1
