"""Build step: raw tables -> entity resolution -> golden records in MongoDB.

Unmatched titles go to the match_rejects table for review.
"""

import json
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import structlog

from katalogi.config import Settings
from katalogi.matching.golden import build_golden
from katalogi.matching.records import (
    ImdbTitle,
    TmdbTitle,
    imdb_title_from_row,
    parse_tmdb,
    pick_finnish_aka,
)
from katalogi.matching.resolve import Reject, resolve
from katalogi.serving.mongo import MongoTitleRepository
from katalogi.sources.wikidata import WikidataIds
from katalogi.storage.mariadb import MariaDbStore, Table

log = structlog.get_logger(__name__)

REJECT_COLUMNS = ("source", "source_id", "title", "year", "reason", "best_candidate", "best_score")


@dataclass
class BuildStats:
    imdb_titles: int
    tmdb_titles: int
    golden_records: int
    rejects: int
    match_rate: float
    by_method: dict[str, int] = field(default_factory=dict)
    reject_reasons: dict[str, int] = field(default_factory=dict)


def _partition(store: MariaDbStore, table: Table, run_date: date) -> date:
    found = store.latest_partition(table, run_date)
    if found is None:
        raise RuntimeError(f"{table} has no data on or before {run_date}: run the ingest first")
    return found


def load_imdb(store: MariaDbStore, run_date: date) -> list[ImdbTitle]:
    day = _partition(store, "raw_imdb_title_basics", run_date)
    akas: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in store.fetch_all(
        "SELECT title_id, ordering, title, types FROM raw_imdb_title_akas WHERE ingest_date = %s",
        (day,),
    ):
        akas[row["title_id"]].append(row)
    rows = store.fetch_all(
        "SELECT b.*, r.average_rating, r.num_votes FROM raw_imdb_title_basics b "
        "LEFT JOIN raw_imdb_title_ratings r "
        "ON r.ingest_date = b.ingest_date AND r.tconst = b.tconst "
        "WHERE b.ingest_date = %s",
        (day,),
    )
    titles = (imdb_title_from_row(r, pick_finnish_aka(akas.get(r["tconst"], []))) for r in rows)
    return [t for t in titles if t is not None]


def load_tmdb(store: MariaDbStore, run_date: date) -> list[TmdbTitle]:
    day = _partition(store, "raw_tmdb_titles", run_date)
    return [
        parse_tmdb(row["media_type"], json.loads(row["payload"]))
        for row in store.iter_rows(
            "SELECT media_type, payload FROM raw_tmdb_titles WHERE ingest_date = %s", (day,)
        )
    ]


def load_wikidata(store: MariaDbStore, run_date: date) -> list[WikidataIds]:
    day = store.latest_partition("raw_wikidata_ids", run_date)
    if day is None:
        log.warning("wikidata_missing", note="building without Wikidata links")
        return []
    return [
        WikidataIds(
            qid=r["wikidata_qid"],
            imdb_id=r["imdb_id"],
            tmdb_movie_id=r["tmdb_movie_id"],
            tmdb_tv_id=r["tmdb_tv_id"],
            countries=tuple(c for c in (r["countries"] or "").split(",") if c),
        )
        for r in store.fetch_all("SELECT * FROM raw_wikidata_ids WHERE ingest_date = %s", (day,))
    ]


def _reject_row(r: Reject) -> tuple[Any, ...]:
    title = r.title[:1024] if r.title else None
    return (r.source, r.source_id, title, r.year, r.reason, r.best_candidate, r.best_score)


def run(
    settings: Settings,
    store: MariaDbStore,
    repository: MongoTitleRepository,
    run_date: date,
) -> BuildStats:
    imdb_titles = load_imdb(store, run_date)
    tmdb_titles = load_tmdb(store, run_date)
    wikidata = load_wikidata(store, run_date)

    matches, rejects = resolve(
        imdb_titles, tmdb_titles, wikidata, min_confidence=settings.match_min_confidence
    )

    wikidata_by_imdb: dict[str, WikidataIds] = {}
    for w in sorted(wikidata, key=lambda w: w.qid):  # lowest QID wins if an id maps to two
        wikidata_by_imdb.setdefault(w.imdb_id, w)
    now = datetime.now(UTC)
    golden = [build_golden(m, wikidata_by_imdb.get(m.imdb.imdb_id), now) for m in matches]

    repository.ensure_indexes()
    # Titles that left the scope are removed too, as the cloud publish does.
    _, removed = repository.replace_catalogue(
        golden, max_removed_fraction=settings.publish_max_removed_fraction
    )
    store.replace_partition(
        "match_rejects",
        run_date,
        REJECT_COLUMNS,
        (_reject_row(r) for r in rejects),
        partition_column="build_date",
    )

    stats = BuildStats(
        imdb_titles=len(imdb_titles),
        tmdb_titles=len(tmdb_titles),
        golden_records=len(golden),
        rejects=len(rejects),
        match_rate=round(len(golden) / len(imdb_titles), 4) if imdb_titles else 0.0,
        by_method=dict(Counter(m.method for m in matches)),
        reject_reasons=dict(Counter(r.reason for r in rejects)),
    )
    log.info("build_finished", run_date=run_date.isoformat(), removed=len(removed), **asdict(stats))
    return stats
