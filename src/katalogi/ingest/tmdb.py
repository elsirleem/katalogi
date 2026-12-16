"""TMDB ingest: fetch the full payload for in-scope titles.

TMDB ids come from Wikidata where it has them, otherwise from TMDB's /find endpoint.
Fetched titles are saved in batches, so an interrupted run resumes where it stopped.

Two modes:
- full (local default): fetch every in-scope title.
- incremental (cloud, daily): fetch titles never fetched before, plus titles whose TMDB id
  appears in TMDB's /changes lists since the last run. If the last run is more than
  14 days old (the most /changes covers), fall back to full.

Every saved title is also published as a title-changed event.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import structlog

from katalogi.config import Settings
from katalogi.events import EventPublisher, NullPublisher, TitleChanged
from katalogi.sources.http import RetryableStatusError
from katalogi.sources.tmdb import MediaType, TmdbClient, TmdbRef
from katalogi.storage.base import RawStore

log = structlog.get_logger(__name__)

COLUMNS = ("media_type", "tmdb_id", "lookup_imdb_id", "payload", "fetched_at")
SAVE_EVERY = 200
# Tolerate a few titles failing (deleted upstream, persistent errors), not a broken run.
MAX_FAILURE_RATIO = 0.05
# TMDB's /changes accepts a window of at most 14 days.
MAX_CHANGES_WINDOW_DAYS = 14

IMDB_TYPE_TO_MEDIA: dict[str, MediaType] = {
    "movie": "movie",
    "tvSeries": "tv",
    "tvMiniSeries": "tv",
}


@dataclass(frozen=True)
class Todo:
    imdb_id: str
    media: MediaType
    known_ref: TmdbRef | None  # from an earlier fetch or from Wikidata


@dataclass(frozen=True)
class Incremental:
    """What incremental mode knows: earlier fetches, and what changed since."""

    known: dict[str, TmdbRef]  # IMDb id -> TMDB title fetched for it before
    changed: set[TmdbRef]


def plan(
    candidates: list[tuple[str, str]],
    wikidata_refs: dict[str, TmdbRef],
    already_fetched: set[str],
    incremental: Incremental | None = None,
) -> list[Todo]:
    todo = []
    for imdb_id, title_type in candidates:
        media = IMDB_TYPE_TO_MEDIA.get(title_type)
        if media is None or imdb_id in already_fetched:
            continue
        if incremental is not None and (known := incremental.known.get(imdb_id)):
            if known in incremental.changed:
                todo.append(Todo(imdb_id, media, known))
            continue  # fetched before and unchanged since
        ref = wikidata_refs.get(imdb_id)
        todo.append(Todo(imdb_id, media, ref if ref and ref.media == media else None))
    return todo


Row = tuple[Any, ...]
Outcome = Row | Exception | None


def fetch(client: TmdbClient, item: Todo) -> Row | None:
    """One title's raw row (see COLUMNS), or None if TMDB has no matching title."""
    payload = client.get_title(*item.known_ref) if item.known_ref else None
    if payload is None:  # no known id, or a stale one
        refs = [r for r in client.find_by_imdb_id(item.imdb_id) if r.media == item.media]
        if not refs:
            return None
        payload = client.get_title(*refs[0])
        if payload is None:
            return None
    fetched_at = datetime.now(UTC).replace(tzinfo=None)  # naive UTC: MariaDB DATETIME
    return (item.media, int(payload["id"]), item.imdb_id, payload, fetched_at)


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


def incremental_inputs(store: RawStore, client: TmdbClient, run_date: date) -> Incremental | None:
    """Earlier fetches and TMDB's changes since the last run, or None to fetch everything."""
    last_run = store.latest_partition("raw_tmdb_titles", run_date - timedelta(days=1))
    if last_run is None:
        log.info("tmdb_full_fetch", reason="no earlier run")
        return None
    if (run_date - last_run).days >= MAX_CHANGES_WINDOW_DAYS:
        log.info("tmdb_full_fetch", reason="last run too old for /changes", last_run=str(last_run))
        return None
    # From the last run's date, not the day after: a change made later that day is kept.
    changed = {
        TmdbRef(media, tmdb_id)
        for media in ("movie", "tv")
        for tmdb_id in client.changed_ids(media, last_run, run_date)
    }
    known = store.latest_tmdb_refs(before=run_date)
    log.info("tmdb_changes", since=str(last_run), changed=len(changed), known=len(known))
    return Incremental(known=known, changed=changed)


def _candidates(store: RawStore, run_date: date) -> list[tuple[str, str]]:
    imdb_date = store.latest_partition("raw_imdb_title_basics", run_date)
    if imdb_date is None:
        raise RuntimeError(f"No IMDb data on or before {run_date}: run ingest-imdb first")
    rows = store.read_partition("raw_imdb_title_basics", imdb_date, ("tconst", "title_type"))
    return sorted((r["tconst"], r["title_type"]) for r in rows)


def _wikidata_refs(store: RawStore, run_date: date) -> dict[str, TmdbRef]:
    refs: dict[str, TmdbRef] = {}
    wd_date = store.latest_partition("raw_wikidata_ids", run_date)
    if wd_date is None:
        return refs
    rows = store.read_partition(
        "raw_wikidata_ids", wd_date, ("wikidata_qid", "imdb_id", "tmdb_movie_id", "tmdb_tv_id")
    )
    for r in sorted(rows, key=lambda r: r["wikidata_qid"]):  # lowest QID wins
        if r["tmdb_movie_id"]:
            refs.setdefault(r["imdb_id"], TmdbRef("movie", int(r["tmdb_movie_id"])))
        elif r["tmdb_tv_id"]:
            refs.setdefault(r["imdb_id"], TmdbRef("tv", int(r["tmdb_tv_id"])))
    return refs


def run(
    settings: Settings,
    store: RawStore,
    client: TmdbClient,
    run_date: date,
    publisher: EventPublisher | None = None,
) -> int:
    publisher = publisher or NullPublisher()
    candidates = _candidates(store, run_date)
    wikidata_refs = _wikidata_refs(store, run_date)
    already = {
        r["lookup_imdb_id"]
        for r in store.read_partition("raw_tmdb_titles", run_date, ("lookup_imdb_id",))
    }
    incremental = incremental_inputs(store, client, run_date) if settings.tmdb_incremental else None
    todo = plan(candidates, wikidata_refs, already, incremental)
    log.info(
        "tmdb_ingest_started",
        mode="incremental" if incremental else "full",
        candidates=len(candidates),
        already_fetched=len(already),
        to_fetch=len(todo),
        with_known_id=sum(1 for t in todo if t.known_ref),
    )

    saved = not_found = failed = published = 0
    buffer: list[Row] = []

    def save() -> None:
        nonlocal saved, published
        saved += store.append("raw_tmdb_titles", run_date, COLUMNS, buffer)
        # Events go out only after their rows are stored: a subscriber never sees a title
        # that isn't in the raw zone.
        for media, _, imdb_id, payload, fetched_at in buffer:
            publisher.publish(
                TitleChanged.from_payload(
                    media, payload, imdb_id=imdb_id, ingest_date=run_date, fetched_at=fetched_at
                )
            )
        published += publisher.flush()
        buffer.clear()

    with ThreadPoolExecutor(max_workers=settings.tmdb_workers) as pool:
        for done, result in enumerate(pool.map(_safe(fetch, client), todo), start=1):
            if isinstance(result, Exception):
                failed += 1
            elif result is None:
                not_found += 1
            else:
                buffer.append(result)
            if len(buffer) >= SAVE_EVERY:
                save()
            if done % 500 == 0:
                log.info("tmdb_progress", done=done, of=len(todo), failed=failed)
    save()

    log.info(
        "tmdb_ingested",
        run_date=run_date.isoformat(),
        saved=saved,
        events_published=published,
        not_found=not_found,
        failed=failed,
    )
    if todo and failed > max(10, MAX_FAILURE_RATIO * len(todo)):
        raise RuntimeError(f"{failed} of {len(todo)} TMDB fetches failed; see warnings above")
    return saved
