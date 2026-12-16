"""MariaDB: raw tables (one partition per ingest date) and staging tables.

Re-running a job for the same date replaces that date's partition in one transaction,
so runs are idempotent and earlier dates are never touched.
"""

from collections.abc import Iterable, Iterator, Sequence
from datetime import date
from itertools import batched
from typing import TYPE_CHECKING, Any, Literal, Self, cast, get_args

import pymysql
import pymysql.cursors

from katalogi.config import Settings
from katalogi.sources.tmdb import MediaType, TmdbRef
from katalogi.storage.base import RawTable, check_identifiers, to_json_text

Table = Literal[
    "raw_imdb_title_basics",
    "raw_imdb_title_ratings",
    "raw_imdb_title_akas",
    "raw_wikidata_ids",
    "raw_tmdb_titles",
    "match_rejects",
]
_TABLES: frozenset[str] = frozenset(get_args(Table))

_TABLE_OPTIONS = "ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"

SCHEMA = (
    f"""CREATE TABLE IF NOT EXISTS raw_imdb_title_basics (
        ingest_date DATE NOT NULL,
        tconst VARCHAR(12) NOT NULL,
        title_type VARCHAR(32) NOT NULL,
        primary_title VARCHAR(1024) NOT NULL,
        original_title VARCHAR(1024),
        is_adult TINYINT,
        start_year SMALLINT,
        end_year SMALLINT,
        runtime_minutes INT,
        genres VARCHAR(255),
        PRIMARY KEY (ingest_date, tconst)
    ) {_TABLE_OPTIONS}""",
    f"""CREATE TABLE IF NOT EXISTS raw_imdb_title_ratings (
        ingest_date DATE NOT NULL,
        tconst VARCHAR(12) NOT NULL,
        average_rating DECIMAL(3, 1) NOT NULL,
        num_votes INT NOT NULL,
        PRIMARY KEY (ingest_date, tconst)
    ) {_TABLE_OPTIONS}""",
    f"""CREATE TABLE IF NOT EXISTS raw_imdb_title_akas (
        ingest_date DATE NOT NULL,
        title_id VARCHAR(12) NOT NULL,
        ordering INT NOT NULL,
        title VARCHAR(1024) NOT NULL,
        region VARCHAR(8),
        language VARCHAR(8),
        types VARCHAR(255),
        attributes VARCHAR(255),
        is_original_title TINYINT,
        PRIMARY KEY (ingest_date, title_id, ordering)
    ) {_TABLE_OPTIONS}""",
    f"""CREATE TABLE IF NOT EXISTS raw_wikidata_ids (
        ingest_date DATE NOT NULL,
        wikidata_qid VARCHAR(16) NOT NULL,
        imdb_id VARCHAR(12) NOT NULL,
        tmdb_movie_id INT,
        tmdb_tv_id INT,
        countries VARCHAR(255),
        PRIMARY KEY (ingest_date, wikidata_qid, imdb_id),
        KEY idx_imdb (ingest_date, imdb_id)
    ) {_TABLE_OPTIONS}""",
    # payload is the TMDB response exactly as received.
    f"""CREATE TABLE IF NOT EXISTS raw_tmdb_titles (
        ingest_date DATE NOT NULL,
        media_type ENUM('movie', 'tv') NOT NULL,
        tmdb_id INT NOT NULL,
        lookup_imdb_id VARCHAR(12),
        payload LONGTEXT NOT NULL CHECK (JSON_VALID(payload)),
        fetched_at DATETIME(6) NOT NULL,
        PRIMARY KEY (ingest_date, media_type, tmdb_id),
        KEY idx_lookup (ingest_date, lookup_imdb_id)
    ) {_TABLE_OPTIONS}""",
    f"""CREATE TABLE IF NOT EXISTS match_rejects (
        build_date DATE NOT NULL,
        source ENUM('imdb', 'tmdb') NOT NULL,
        source_id VARCHAR(32) NOT NULL,
        title VARCHAR(1024),
        year SMALLINT,
        reason VARCHAR(64) NOT NULL,
        best_candidate VARCHAR(32),
        best_score DECIMAL(4, 3),
        PRIMARY KEY (build_date, source, source_id)
    ) {_TABLE_OPTIONS}""",
)

if TYPE_CHECKING:  # the connection class is only generic in the type stubs
    Connection = pymysql.connections.Connection[pymysql.cursors.DictCursor]


def _check(table: str, columns: Sequence[str] = ()) -> None:
    check_identifiers(table, columns, _TABLES)


def _db_value(value: Any) -> Any:
    """Dicts and lists (e.g. a TMDB payload) are stored as JSON text."""
    return to_json_text(value) if isinstance(value, dict | list) else value


def _db_row(row: Sequence[Any]) -> tuple[Any, ...]:
    return tuple(_db_value(v) for v in row)


class MariaDbStore:
    def __init__(self, connection: "Connection") -> None:
        self._conn = connection

    @classmethod
    def connect(cls, settings: Settings) -> Self:
        connection = pymysql.connect(
            host=settings.mariadb_host,
            port=settings.mariadb_port,
            user=settings.mariadb_user,
            password=settings.mariadb_password.get_secret_value(),
            database=settings.mariadb_database,
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=False,
            connect_timeout=10,
        )
        return cls(connection)

    def ensure_schema(self) -> None:
        with self._conn.cursor() as cur:
            for statement in SCHEMA:
                cur.execute(statement)
        self._conn.commit()

    def replace_partition(
        self,
        table: Table,
        partition: date,
        columns: Sequence[str],
        rows: Iterable[Sequence[Any]],
        *,
        partition_column: str = "ingest_date",
        batch_size: int = 2000,
    ) -> int:
        """Swap one date's rows for new ones, atomically."""
        _check(table, [partition_column, *columns])
        insert = _insert_sql(table, [partition_column, *columns])
        written = 0
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    f"DELETE FROM {table} WHERE {partition_column} = %s",  # noqa: S608 - whitelisted
                    (partition,),
                )
                for batch in batched(rows, batch_size):
                    cur.executemany(insert, [(partition, *_db_row(row)) for row in batch])
                    written += len(batch)
            self._conn.commit()
        except BaseException:
            self._conn.rollback()
            raise
        return written

    def upsert(self, table: Table, columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> int:
        """Insert rows, overwriting any with the same primary key."""
        _check(table, columns)
        if not rows:
            return 0
        updates = ", ".join(f"{c} = VALUES({c})" for c in columns)
        sql = f"{_insert_sql(table, columns)} ON DUPLICATE KEY UPDATE {updates}"
        try:
            with self._conn.cursor() as cur:
                cur.executemany(sql, [_db_row(row) for row in rows])
            self._conn.commit()
        except BaseException:
            self._conn.rollback()
            raise
        return len(rows)

    def append(
        self,
        table: RawTable,
        partition: date,
        columns: Sequence[str],
        rows: Sequence[Sequence[Any]],
    ) -> int:
        """Rows with the same primary key are overwritten, so a resumed job can't duplicate."""
        return self.upsert(table, ["ingest_date", *columns], [(partition, *row) for row in rows])

    def read_partition(
        self, table: RawTable, partition: date, columns: Sequence[str]
    ) -> list[dict[str, Any]]:
        _check(table, columns)
        sql = f"SELECT {', '.join(columns)} FROM {table} WHERE ingest_date = %s"  # noqa: S608
        return self.fetch_all(sql, (partition,))

    def latest_tmdb_refs(self, before: date) -> dict[str, TmdbRef]:
        refs: dict[str, TmdbRef] = {}
        for row in self.iter_rows(
            "SELECT lookup_imdb_id, media_type, tmdb_id FROM raw_tmdb_titles "
            "WHERE ingest_date < %s AND lookup_imdb_id IS NOT NULL "
            "ORDER BY ingest_date, fetched_at",
            (before,),
        ):  # oldest first, so the newest fetch per IMDb id wins
            media = cast(MediaType, row["media_type"])
            refs[row["lookup_imdb_id"]] = TmdbRef(media, int(row["tmdb_id"]))
        return refs

    def latest_partition(
        self, table: Table, on_or_before: date, *, partition_column: str = "ingest_date"
    ) -> date | None:
        _check(table, [partition_column])
        sql = f"SELECT MAX({partition_column}) AS d FROM {table} WHERE {partition_column} <= %s"  # noqa: S608
        rows = self.fetch_all(sql, (on_or_before,))
        return cast(date | None, rows[0]["d"]) if rows else None

    def fetch_all(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        with self._conn.cursor() as cur:
            cur.execute(sql, params)
            rows = list(cur.fetchall())
        self._conn.commit()  # end the read transaction so later reads see fresh data
        return rows

    def iter_rows(self, sql: str, params: Sequence[Any] = ()) -> Iterator[dict[str, Any]]:
        """Stream rows from the server without loading the whole result into memory."""
        with self._conn.cursor(pymysql.cursors.SSDictCursor) as cur:
            cur.execute(sql, params)
            yield from cur
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def _insert_sql(table: str, columns: Sequence[str]) -> str:
    placeholders = ", ".join(["%s"] * len(columns))
    return f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})"  # noqa: S608
