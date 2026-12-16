"""IMDb ingest: download the daily dumps, keep the in-scope subset, load it into MariaDB."""

from collections.abc import Sequence
from datetime import date

import polars as pl
import structlog

from katalogi.config import Settings
from katalogi.sources.imdb import DATASETS, ImdbDatasets, scan_tsv
from katalogi.storage.mariadb import MariaDbStore, Table

log = structlog.get_logger(__name__)

# Movies and series only: no episodes, shorts, TV movies, video games.
TITLE_TYPES = ("movie", "tvSeries", "tvMiniSeries")


def select_candidates(
    basics: pl.LazyFrame, ratings: pl.LazyFrame, *, min_votes: int, limit: int
) -> pl.DataFrame:
    """In-scope titles, most-voted first. ``limit`` 0 means no cap."""
    rated = ratings.select(
        "tconst",
        pl.col("averageRating").cast(pl.Float64),
        pl.col("numVotes").cast(pl.Int64),
    ).filter(pl.col("numVotes") >= min_votes)
    query = (
        basics.filter(pl.col("titleType").is_in(TITLE_TYPES) & (pl.col("isAdult") == "0"))
        .join(rated, on="tconst", how="inner")
        .sort(["numVotes", "tconst"], descending=[True, False])
    )
    if limit:
        query = query.head(limit)
    return query.collect(engine="streaming")


def finnish_akas(akas: pl.LazyFrame, tconsts: Sequence[str]) -> pl.DataFrame:
    return akas.filter((pl.col("region") == "FI") & pl.col("titleId").is_in(list(tconsts))).collect(
        engine="streaming"
    )


def _basics_rows(candidates: pl.DataFrame) -> pl.DataFrame:
    def to_int(column: str) -> pl.Expr:
        return pl.col(column).cast(pl.Int32, strict=False)

    return candidates.select(
        "tconst",
        pl.col("titleType").alias("title_type"),
        pl.col("primaryTitle").alias("primary_title"),
        pl.col("originalTitle").alias("original_title"),
        to_int("isAdult").alias("is_adult"),
        to_int("startYear").alias("start_year"),
        to_int("endYear").alias("end_year"),
        to_int("runtimeMinutes").alias("runtime_minutes"),
        "genres",
    )


def _akas_rows(akas: pl.DataFrame) -> pl.DataFrame:
    return akas.select(
        pl.col("titleId").alias("title_id"),
        pl.col("ordering").cast(pl.Int32),
        "title",
        "region",
        "language",
        "types",
        "attributes",
        pl.col("isOriginalTitle").cast(pl.Int8, strict=False).alias("is_original_title"),
    )


def run(settings: Settings, store: MariaDbStore, datasets: ImdbDatasets, run_date: date) -> int:
    raw_dir = settings.raw_dir("imdb") / run_date.isoformat()
    paths = {name: datasets.download(name, raw_dir) for name in DATASETS}

    candidates = select_candidates(
        scan_tsv(paths["title.basics"]),
        scan_tsv(paths["title.ratings"]),
        min_votes=settings.min_imdb_votes,
        limit=settings.ingest_limit,
    )
    akas = finnish_akas(scan_tsv(paths["title.akas"]), candidates["tconst"].to_list())

    basics = _basics_rows(candidates)
    ratings = candidates.select(
        "tconst",
        pl.col("averageRating").alias("average_rating"),
        pl.col("numVotes").alias("num_votes"),
    )
    akas_rows = _akas_rows(akas)
    outputs: list[tuple[Table, pl.DataFrame]] = [
        ("raw_imdb_title_basics", basics),
        ("raw_imdb_title_ratings", ratings),
        ("raw_imdb_title_akas", akas_rows),
    ]
    for table, frame in outputs:
        store.replace_partition(table, run_date, frame.columns, frame.iter_rows())

    log.info(
        "imdb_ingested",
        run_date=run_date.isoformat(),
        titles=basics.height,
        finnish_akas=akas_rows.height,
        min_votes=settings.min_imdb_votes,
        limit=settings.ingest_limit,
    )
    return basics.height
