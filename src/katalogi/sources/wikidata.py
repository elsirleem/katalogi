"""Wikidata SPARQL client: maps IMDb ids to Wikidata items, TMDB ids and countries."""

import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Self, cast

import httpx

from katalogi.sources.http import RateLimiter, Sleep, raise_for_retryable, retrying

IMDB_ID = re.compile(r"^tt\d{7,10}$")

# P345 = IMDb id, P4947 = TMDB movie id, P4983 = TMDB TV id,
# P495 = country of origin, P297 = ISO 3166-1 alpha-2 code.
QUERY_TEMPLATE = """
SELECT ?item ?imdb (SAMPLE(?tmdbMovie) AS ?tmdbMovie) (SAMPLE(?tmdbTv) AS ?tmdbTv)
       (GROUP_CONCAT(DISTINCT ?cc; separator=",") AS ?countries)
WHERE {
  VALUES ?imdb { %s }
  ?item wdt:P345 ?imdb .
  OPTIONAL { ?item wdt:P4947 ?tmdbMovie . }
  OPTIONAL { ?item wdt:P4983 ?tmdbTv . }
  OPTIONAL { ?item wdt:P495 ?country . ?country wdt:P297 ?cc . }
}
GROUP BY ?item ?imdb
"""


@dataclass(frozen=True)
class WikidataIds:
    qid: str
    imdb_id: str
    tmdb_movie_id: int | None = None
    tmdb_tv_id: int | None = None
    countries: tuple[str, ...] = field(default_factory=tuple)


def build_query(imdb_ids: Sequence[str]) -> str:
    bad = [i for i in imdb_ids if not IMDB_ID.match(i)]
    if bad:
        raise ValueError(f"Not IMDb title ids: {bad[:5]}")
    return QUERY_TEMPLATE % " ".join(f'"{i}"' for i in imdb_ids)


def parse_bindings(body: dict[str, Any]) -> list[WikidataIds]:
    rows = []
    for b in body["results"]["bindings"]:
        countries = b.get("countries", {}).get("value", "")
        rows.append(
            WikidataIds(
                qid=b["item"]["value"].rsplit("/", 1)[-1],
                imdb_id=b["imdb"]["value"],
                tmdb_movie_id=_int_or_none(b.get("tmdbMovie", {}).get("value")),
                tmdb_tv_id=_int_or_none(b.get("tmdbTv", {}).get("value")),
                countries=tuple(sorted(c for c in countries.split(",") if c)),
            )
        )
    return rows


def _int_or_none(value: str | None) -> int | None:
    return int(value) if value is not None and value.isdigit() else None


class WikidataClient:
    def __init__(
        self,
        *,
        sparql_url: str = "https://query.wikidata.org/sparql",
        user_agent: str = "katalogi",
        transport: httpx.BaseTransport | None = None,
        sleep: Sleep = time.sleep,
        max_attempts: int = 5,
        max_queries_per_second: float = 1.0,
    ) -> None:
        # Wikidata asks bots for a descriptive User-Agent with a way to reach the operator.
        self._http = httpx.Client(
            headers={"User-Agent": user_agent, "Accept": "application/sparql-results+json"},
            timeout=httpx.Timeout(90.0, connect=10.0),
            transport=transport,
        )
        self._url = sparql_url
        self._limiter = RateLimiter(max_queries_per_second, sleep=sleep)
        self._retry = retrying(max_attempts=max_attempts, sleep=sleep)

    def lookup_imdb_ids(self, imdb_ids: Sequence[str]) -> list[WikidataIds]:
        if not imdb_ids:
            return []
        response: httpx.Response = self._retry(self._post, build_query(imdb_ids))
        return parse_bindings(cast(dict[str, Any], response.json()))

    def _post(self, query: str) -> httpx.Response:
        self._limiter.acquire()
        response = self._http.post(self._url, data={"query": query})
        raise_for_retryable(response)
        response.raise_for_status()
        return response

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
