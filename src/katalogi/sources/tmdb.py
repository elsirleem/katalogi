"""TMDB API v3 client. Returns raw JSON; parsing happens downstream."""

import time
from collections.abc import Iterator
from datetime import date
from typing import Any, Literal, NamedTuple, Self, cast

import httpx

from katalogi.sources.http import RateLimiter, Sleep, raise_for_retryable, retrying

MediaType = Literal["movie", "tv"]

# One call per title returns everything we need: Finnish + English text,
# IMDb cross-reference, people and Finnish streaming availability.
TITLE_APPENDS = "translations,external_ids,credits,watch/providers"

JsonObject = dict[str, Any]


class TmdbRef(NamedTuple):
    media: MediaType
    tmdb_id: int


class TmdbClient:
    def __init__(
        self,
        token: str,
        *,
        base_url: str = "https://api.themoviedb.org/3",
        max_requests_per_second: float = 20.0,
        user_agent: str = "katalogi",
        transport: httpx.BaseTransport | None = None,
        sleep: Sleep = time.sleep,
        max_attempts: int = 5,
    ) -> None:
        if not token:
            raise ValueError("TMDB token is empty: set TMDB_READ_ACCESS_TOKEN in .env")
        self._http = httpx.Client(
            base_url=base_url,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "User-Agent": user_agent,
            },
            timeout=httpx.Timeout(20.0, connect=10.0),
            transport=transport,
        )
        self._limiter = RateLimiter(max_requests_per_second, sleep=sleep)
        self._retry = retrying(max_attempts=max_attempts, sleep=sleep)

    def get_title(self, media: MediaType, tmdb_id: int) -> JsonObject | None:
        """Full title payload with appends, or None if TMDB doesn't know the id."""
        return self._get(
            f"/{media}/{tmdb_id}",
            {"language": "en-US", "append_to_response": TITLE_APPENDS},
        )

    def find_by_imdb_id(self, imdb_id: str) -> list[TmdbRef]:
        body = self._get(f"/find/{imdb_id}", {"external_source": "imdb_id"}) or {}
        refs = [TmdbRef("movie", int(r["id"])) for r in body.get("movie_results", [])]
        refs += [TmdbRef("tv", int(r["id"])) for r in body.get("tv_results", [])]
        return refs

    def changed_ids(self, media: MediaType, start: date, end: date) -> Iterator[int]:
        """Ids of titles changed in [start, end] (TMDB allows up to 14 days), all pages."""
        page, total_pages = 1, 1
        while page <= total_pages:
            params = {"start_date": start.isoformat(), "end_date": end.isoformat(), "page": page}
            body = self._get(f"/{media}/changes", params) or {}
            total_pages = int(body.get("total_pages", 0))
            for item in body.get("results", []):
                if not item.get("adult", False):
                    yield int(item["id"])
            page += 1

    def _get(self, path: str, params: dict[str, Any]) -> JsonObject | None:
        response: httpx.Response = self._retry(self._request, path, params)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return cast(JsonObject, response.json())

    def _request(self, path: str, params: dict[str, Any]) -> httpx.Response:
        self._limiter.acquire()
        response = self._http.get(path, params=params)
        raise_for_retryable(response)
        return response

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
