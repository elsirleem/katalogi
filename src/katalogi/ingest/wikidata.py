"""Wikidata ingest: cross-reference ids for every in-scope IMDb title."""

from datetime import date
from itertools import batched

import structlog

from katalogi.config import Settings
from katalogi.sources.wikidata import WikidataClient, WikidataIds
from katalogi.storage.mariadb import MariaDbStore

log = structlog.get_logger(__name__)

COLUMNS = ("wikidata_qid", "imdb_id", "tmdb_movie_id", "tmdb_tv_id", "countries")


def candidate_imdb_ids(store: MariaDbStore, run_date: date) -> list[str]:
    imdb_date = store.latest_partition("raw_imdb_title_basics", run_date)
    if imdb_date is None:
        raise RuntimeError(f"No IMDb data on or before {run_date}: run ingest-imdb first")
    rows = store.fetch_all(
        "SELECT tconst FROM raw_imdb_title_basics WHERE ingest_date = %s ORDER BY tconst",
        (imdb_date,),
    )
    return [r["tconst"] for r in rows]


def run(settings: Settings, store: MariaDbStore, client: WikidataClient, run_date: date) -> int:
    imdb_ids = candidate_imdb_ids(store, run_date)
    found: list[WikidataIds] = []
    looked_up = 0
    for batch in batched(imdb_ids, settings.wikidata_batch_size):
        found += client.lookup_imdb_ids(batch)
        looked_up += len(batch)
        log.info("wikidata_progress", looked_up=looked_up, of=len(imdb_ids))

    store.replace_partition(
        "raw_wikidata_ids",
        run_date,
        COLUMNS,
        ((w.qid, w.imdb_id, w.tmdb_movie_id, w.tmdb_tv_id, ",".join(w.countries)) for w in found),
    )
    with_tmdb = sum(1 for w in found if w.tmdb_movie_id or w.tmdb_tv_id)
    log.info(
        "wikidata_ingested",
        run_date=run_date.isoformat(),
        imdb_ids=len(imdb_ids),
        items=len(found),
        with_tmdb_id=with_tmdb,
    )
    return len(found)
