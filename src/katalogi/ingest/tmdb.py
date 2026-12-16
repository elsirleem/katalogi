"""TMDB ingest: fetch the full payload for every in-scope title.

TMDB ids come from Wikidata where it has them, otherwise from TMDB's /find endpoint.
Fetched titles are saved in batches, so an interrupted run resumes where it stopped.
"""

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import httpx
import structlog

from katalogi.config import Settings
from katalogi.sources.http import RetryableStatusError
from katalogi.sources.tmdb import MediaType, TmdbClient, TmdbRef
from katalogi.storage.mariadb import MariaDbStore

log = structlog.get_logger(__name__)

COLUMNS = ("ingest_date", "media_type", "tmdb_id", "lookup_imdb_id", "payload", "fetched_at")
SAVE_EVERY = 200
# Tolerate a few titles failing (deleted upstream, persistent errors), not a broken run.
MAX_FAILURE_RATIO = 0.05

IMDB_TYPE_TO_MEDIA: dict[str, MediaType] = {
    "movie": "movie",
    "tvSeries": "tv",
    "tvMiniSeries": "tv",
}


@dataclass(frozen=True)
class Todo:
    imdb_id: str
    media: MediaType
    known_ref: TmdbRef | None  # from Wikidata, if it had one


def plan(
    candidates: list[tuple[str, str]],
    wikidata_refs: dict[str, TmdbRef],
    already_fetched: set[str],
) -> list[Todo]:
    todo = []
    for imdb_id, title_type in candidates:
        media = IMDB_TYPE_TO_MEDIA.get(title_type)
        if media is None or imdb_id in already_fetched:
            continue
        ref = wikidata_refs.get(imdb_id)
        todo.append(Todo(imdb_id, media, ref if ref and ref.media == media else None))
    return todo


def fetch(client: TmdbClient, item: Todo) -> tuple[Any, ...] | None:
    """One title's raw row, or None if TMDB has no matching title."""
    payload = client.get_title(*item.known_ref) if item.known_ref else None
    if payload is None:  # no Wikidata mapping, or a stale one
        refs = [r for r in client.find_by_imdb_id(item.imdb_id) if r.media == item.media]
        if not refs:
            return None
        payload = client.get_title(*refs[0])
        if payload is None:
            return None
    return (
        item.media,
        int(payload["id"]),
        item.imdb_id,
        json.dumps(payload, ensure_ascii=False),
        datetime.now(UTC).replace(tzinfo=None),
    )


Row = tuple[Any, ...]
Outcome = Row | Exception | None


def _safe(
    fn: Callable[[TmdbClient, Todo], Row | None], client: TmdbClient
) -> Callable[[Todo], Outcome]:
    """Turn per-title HTTP failures into values, so one bad title doesn't stop the run."""

    def call(item: Todo) -> Outcome:
        try:
            return fn(client, item)
        except (httpx.HTTPError, RetryableStatusError) as exc:
            log.warning("tmdb_fetch_failed", imdb_id=item.imdb_id, error=str(exc))
            return exc

    return call


def run(settings: Settings, store: MariaDbStore, client: TmdbClient, run_date: date) -> int:
    imdb_date = store.latest_partition("raw_imdb_title_basics", run_date)
    if imdb_date is None:
        raise RuntimeError(f"No IMDb data on or before {run_date}: run ingest-imdb first")
    candidates = [
        (r["tconst"], r["title_type"])
        for r in store.fetch_all(
            "SELECT tconst, title_type FROM raw_imdb_title_basics WHERE ingest_date = %s",
            (imdb_date,),
        )
    ]

    wikidata_refs: dict[str, TmdbRef] = {}
    if wd_date := store.latest_partition("raw_wikidata_ids", run_date):
        for r in store.fetch_all(
            "SELECT imdb_id, tmdb_movie_id, tmdb_tv_id FROM raw_wikidata_ids "
            "WHERE ingest_date = %s ORDER BY wikidata_qid",
            (wd_date,),
        ):
            if r["tmdb_movie_id"]:
                wikidata_refs.setdefault(r["imdb_id"], TmdbRef("movie", r["tmdb_movie_id"]))
            elif r["tmdb_tv_id"]:
                wikidata_refs.setdefault(r["imdb_id"], TmdbRef("tv", r["tmdb_tv_id"]))

    already = {
        r["lookup_imdb_id"]
        for r in store.fetch_all(
            "SELECT lookup_imdb_id FROM raw_tmdb_titles WHERE ingest_date = %s",
            (run_date,),
        )
    }
    todo = plan(candidates, wikidata_refs, already)
    log.info(
        "tmdb_ingest_started",
        candidates=len(candidates),
        already_fetched=len(already),
        to_fetch=len(todo),
        via_wikidata=sum(1 for t in todo if t.known_ref),
    )

    saved = not_found = failed = 0
    buffer: list[Row] = []
    with ThreadPoolExecutor(max_workers=settings.tmdb_workers) as pool:
        for done, result in enumerate(pool.map(_safe(fetch, client), todo), start=1):
            if isinstance(result, Exception):
                failed += 1
            elif result is None:
                not_found += 1
            else:
                buffer.append((run_date, *result))
            if len(buffer) >= SAVE_EVERY:
                saved += store.upsert("raw_tmdb_titles", COLUMNS, buffer)
                buffer.clear()
            if done % 500 == 0:
                log.info("tmdb_progress", done=done, of=len(todo), failed=failed)
    saved += store.upsert("raw_tmdb_titles", COLUMNS, buffer)

    log.info(
        "tmdb_ingested",
        run_date=run_date.isoformat(),
        saved=saved,
        not_found=not_found,
        failed=failed,
    )
    if todo and failed > max(10, MAX_FAILURE_RATIO * len(todo)):
        raise RuntimeError(f"{failed} of {len(todo)} TMDB fetches failed; see warnings above")
    return saved
