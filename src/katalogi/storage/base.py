"""What the ingest jobs need from a raw store.

Two implementations: MariaDB for the local "on-prem" stack, and GCS + BigQuery in the cloud.
The ingest logic is the same for both; only where the rows land changes.
"""

import json
import re
from collections.abc import Iterable, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal, Protocol, get_args

from katalogi.sources.tmdb import TmdbRef

RawTable = Literal[
    "raw_imdb_title_basics",
    "raw_imdb_title_ratings",
    "raw_imdb_title_akas",
    "raw_wikidata_ids",
    "raw_tmdb_titles",
]
RAW_TABLES: frozenset[str] = frozenset(get_args(RawTable))

# Every raw table is partitioned by the date its data was ingested.
PARTITION_COLUMN = "ingest_date"

_IDENTIFIER = re.compile(r"^[a-z_]+$")


class RawStore(Protocol):
    def replace_partition(
        self,
        table: RawTable,
        partition: date,
        columns: Sequence[str],
        rows: Iterable[Sequence[Any]],
    ) -> int:
        """Swap one date's rows for new ones. Re-running a date gives the same result."""

    def append(
        self,
        table: RawTable,
        partition: date,
        columns: Sequence[str],
        rows: Sequence[Sequence[Any]],
    ) -> int:
        """Add rows to a date's partition, for jobs that save as they go and can resume."""

    def latest_partition(self, table: RawTable, on_or_before: date) -> date | None: ...

    def read_partition(
        self, table: RawTable, partition: date, columns: Sequence[str]
    ) -> list[dict[str, Any]]: ...

    def latest_tmdb_refs(self, before: date) -> dict[str, TmdbRef]:
        """The most recent TMDB title fetched for each IMDb id, from partitions before a date."""


def check_identifiers(table: str, columns: Sequence[str], allowed: frozenset[str]) -> None:
    """Table and column names are interpolated into SQL, so only known identifiers pass."""
    if table not in allowed:
        raise ValueError(f"Unknown table: {table}")
    for column in columns:
        if not _IDENTIFIER.match(column):
            raise ValueError(f"Bad column name: {column}")


def json_default(value: Any) -> Any:
    """Serialize the types raw rows contain (dates, timestamps, decimals) to JSON."""
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):  # e.g. ratings, DECIMAL(3,1): a JSON number BigQuery loads
        return float(value)
    raise TypeError(f"Can't serialize {type(value).__name__}")


def to_json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=json_default)
