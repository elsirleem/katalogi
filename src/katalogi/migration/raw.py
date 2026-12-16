"""MariaDB -> GCS -> BigQuery for the raw tables, and the checks that prove nothing changed.

export: every partition of every raw table goes through the cloud raw store, exactly like a
cloud ingest run: a file in the raw zone, then a load into the same partition in BigQuery.
Re-running replaces the same partitions, so it's idempotent.

reconcile: for each table and partition, compare the row count and a checksum computed the
same way on both sides. The checksum hashes each row's canonical text and adds the hashes
modulo 2^64, so row order doesn't matter but every value does.
"""

import hashlib
import json
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import structlog

from katalogi.storage.base import PARTITION_COLUMN, RawStore, RawTable
from katalogi.storage.mariadb import MariaDbStore

log = structlog.get_logger(__name__)

# Migrated in this order; each table's columns come from MariaDB itself.
RAW_TABLES: tuple[RawTable, ...] = (
    "raw_imdb_title_basics",
    "raw_imdb_title_ratings",
    "raw_imdb_title_akas",
    "raw_wikidata_ids",
    "raw_tmdb_titles",
)
JSON_COLUMNS = frozenset({"payload"})  # stored as text in MariaDB, as JSON in BigQuery


@dataclass(frozen=True)
class PartitionCheck:
    table: str
    partition: date
    mariadb_rows: int
    bigquery_rows: int
    mariadb_checksum: str
    bigquery_checksum: str

    @property
    def ok(self) -> bool:
        return (self.mariadb_rows, self.mariadb_checksum) == (
            self.bigquery_rows,
            self.bigquery_checksum,
        )


def mariadb_columns(maria: MariaDbStore, table: RawTable) -> list[str]:
    """The table's columns in order, without the partition column."""
    rows = maria.fetch_all(
        "SELECT column_name AS c FROM information_schema.columns "
        "WHERE table_schema = DATABASE() AND table_name = %s ORDER BY ordinal_position",
        (table,),
    )
    return [r["c"] for r in rows if r["c"] != PARTITION_COLUMN]


def mariadb_partitions(maria: MariaDbStore, table: RawTable) -> list[date]:
    rows = maria.fetch_all(
        f"SELECT DISTINCT {PARTITION_COLUMN} AS d FROM {table} ORDER BY d"  # noqa: S608 - fixed names
    )
    return [r["d"] for r in rows]


def _mariadb_rows(
    maria: MariaDbStore, table: RawTable, partition: date, columns: Sequence[str]
) -> Iterator[dict[str, Any]]:
    sql = (
        f"SELECT {', '.join(columns)} FROM {table} "  # noqa: S608 - names from information_schema
        f"WHERE {PARTITION_COLUMN} = %s ORDER BY {columns[0]}"
    )
    for row in maria.iter_rows(sql, (partition,)):
        yield {c: json.loads(v) if c in JSON_COLUMNS else v for c, v in row.items()}


def export(
    maria: MariaDbStore, cloud: RawStore, *, only: date | None = None
) -> dict[tuple[str, date], int]:
    """Copy every raw partition (or one date) to the cloud store. Returns rows per partition."""
    written: dict[tuple[str, date], int] = {}
    for table in RAW_TABLES:
        columns = mariadb_columns(maria, table)
        for day in mariadb_partitions(maria, table):
            if only is not None and day != only:
                continue
            rows = ([r[c] for c in columns] for r in _mariadb_rows(maria, table, day, columns))
            written[(table, day)] = cloud.replace_partition(table, day, columns, rows)
            log.info(
                "partition_exported", table=table, partition=str(day), rows=written[(table, day)]
            )
    return written


# --- Reconciliation ----------------------------------------------------------


def _normalize_json(value: Any) -> Any:
    """JSON numbers like 8.0 may come back as 8 from BigQuery's JSON type: compare them equal."""
    if isinstance(value, dict):
        return {k: _normalize_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_normalize_json(v) for v in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def canonical(value: Any) -> str:
    """One text form per value, whichever database it came from."""
    if value is None:
        return "\\N"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, Decimal | float):
        return format(Decimal(str(value)).normalize(), "f")
    if isinstance(value, datetime):  # MariaDB: naive UTC; BigQuery: aware UTC
        naive = value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value
        return naive.isoformat(timespec="microseconds")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict | list):
        return json.dumps(
            _normalize_json(value), sort_keys=True, ensure_ascii=False, separators=(",", ":")
        )
    return str(value)


def checksum(rows: Iterable[Mapping[str, Any]], columns: Sequence[str]) -> tuple[int, str]:
    """(row count, order-independent checksum) over the given columns."""
    total = count = 0
    for row in rows:
        text = "\x1f".join(canonical(row[c]) for c in columns)
        total = (total + int(hashlib.sha256(text.encode()).hexdigest()[:16], 16)) % 2**64
        count += 1
    return count, f"{total:016x}"


def reconcile(
    maria: MariaDbStore, cloud: RawStore, *, only: date | None = None
) -> list[PartitionCheck]:
    checks = []
    for table in RAW_TABLES:
        columns = mariadb_columns(maria, table)
        for day in mariadb_partitions(maria, table):
            if only is not None and day != only:
                continue
            m_rows, m_sum = checksum(_mariadb_rows(maria, table, day, columns), columns)
            b_rows, b_sum = checksum(cloud.read_partition(table, day, columns), columns)
            check = PartitionCheck(table, day, m_rows, b_rows, m_sum, b_sum)
            log.info("partition_reconciled", **check.__dict__, partition_ok=check.ok)
            checks.append(check)
    return checks
