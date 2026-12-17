"""Semantic search: embed the query with the model that embedded the titles, then find the
nearest titles with BigQuery VECTOR_SEARCH (ADR-0010). One query per search, about 1-3 s.

The API is public, so every search is capped:
- each query may bill at most `max_bytes_billed`;
- BigQuery's daily query quota for the API's identity (terraform/envs/dev/ai.tf) stops a
  flood inside the free tier;
- identical searches are answered from a cache for an hour.
Over a limit, a search fails with SearchUnavailable (HTTP 503) instead of costing money.
"""

import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any, Protocol

import structlog

from katalogi.config import Settings
from katalogi.serving.mongo import Neighbour

log = structlog.get_logger(__name__)

EMBEDDING_DIMENSIONS = 768  # as dbt's embedding_dimensions: vectors must have the same size
CACHE_SIZE = 256
CACHE_SECONDS = 3600.0

SEARCH_SQL = """
select base.katalogi_id, 1 - distance as score
from vector_search(
    table `{embeddings}`, 'embedding',
    (
        select ml_generate_embedding_result as embedding
        from ml.generate_embedding(
            model `{model}`,
            (select @query as content),
            struct({dimensions} as output_dimensionality, 'RETRIEVAL_QUERY' as task_type)
        )
        where ml_generate_embedding_status = ''
    ),
    top_k => @limit,
    distance_type => 'COSINE'
)
order by distance
"""


class SearchUnavailable(Exception):
    """Search can't answer now: not configured, over a cost limit, or the backend failed."""


class SemanticSearch(Protocol):
    def nearest(self, query: str, limit: int) -> list[Neighbour]: ...


class Cache:
    """A small thread-safe LRU cache whose entries expire."""

    def __init__(
        self,
        size: int = CACHE_SIZE,
        ttl: float = CACHE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._size, self._ttl, self._clock = size, ttl, clock
        self._entries: OrderedDict[Any, tuple[float, list[Neighbour]]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: Any) -> list[Neighbour] | None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None or self._clock() - entry[0] >= self._ttl:
                self._entries.pop(key, None)
                return None
            self._entries.move_to_end(key)
            return entry[1]

    def put(self, key: Any, value: list[Neighbour]) -> None:
        with self._lock:
            self._entries[key] = (self._clock(), value)
            self._entries.move_to_end(key)
            while len(self._entries) > self._size:
                self._entries.popitem(last=False)


def normalize(query: str) -> str:
    return " ".join(query.split()).lower()


class BigQuerySemanticSearch:
    def __init__(self, settings: Settings, cache: Cache | None = None) -> None:
        self._settings = settings
        self._cache = cache or Cache()
        self._client: Any = None  # created on the first search: startup stays fast
        self._lock = threading.Lock()
        project = settings.gcp_project_id
        self._sql = SEARCH_SQL.format(
            embeddings=f"{project}.{settings.bigquery_marts_dataset}.title_embeddings",
            model=f"{project}.{settings.bigquery_ai_dataset}.embedding_model",
            dimensions=EMBEDDING_DIMENSIONS,
        )

    def _bigquery(self) -> Any:
        with self._lock:
            if self._client is None:
                from google.cloud import bigquery  # heavy: only searches need it

                self._client = bigquery.Client(
                    project=self._settings.gcp_project_id, location=self._settings.gcp_location
                )
            return self._client

    def nearest(self, query: str, limit: int) -> list[Neighbour]:
        if not self._settings.gcp_project_id:
            raise SearchUnavailable("Semantic search runs on BigQuery, which isn't configured here")
        key = (normalize(query), limit)
        if (cached := self._cache.get(key)) is not None:
            return cached

        from google.api_core import exceptions
        from google.cloud import bigquery

        config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter("query", "STRING", query),
                bigquery.ScalarQueryParameter("limit", "INT64", limit),
            ],
            maximum_bytes_billed=self._settings.semantic_search_max_bytes_billed,
        )
        started = time.perf_counter()
        try:
            job = self._bigquery().query(self._sql, job_config=config)
            rows = list(job.result(timeout=30))
        except exceptions.GoogleAPICallError as exc:
            reason = _reason(exc)
            log.warning("semantic_search_failed", reason=reason, error=str(exc)[:300])
            if reason in {"quotaExceeded", "bytesBilledLimitExceeded", "rateLimitExceeded"}:
                raise SearchUnavailable("Search is over its usage limit; try again later") from exc
            raise SearchUnavailable("Search failed; try again later") from exc
        if not rows:  # the query couldn't be embedded
            raise SearchUnavailable("Search failed; try again later")

        hits = [Neighbour(row["katalogi_id"], round(row["score"], 4)) for row in rows]
        log.info(
            "semantic_search",
            seconds=round(time.perf_counter() - started, 2),
            bytes_billed=job.total_bytes_billed,
            results=len(hits),
        )
        self._cache.put(key, hits)
        return hits


def _reason(exc: Exception) -> str:
    errors = getattr(exc, "errors", None) or [{}]
    first = errors[0] if isinstance(errors[0], dict) else {}
    return str(first.get("reason", ""))
