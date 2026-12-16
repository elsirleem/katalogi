"""In-memory stand-ins for the raw store and event publisher, for unit tests."""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import date
from typing import Any

from katalogi.events import TitleChanged
from katalogi.sources.tmdb import MediaType, TmdbRef
from katalogi.storage.base import RawTable


class MemoryRawStore:
    """Implements katalogi.storage.base.RawStore with dicts: {table: {date: [row dicts]}}."""

    def __init__(self) -> None:
        self.tables: dict[str, dict[date, list[dict[str, Any]]]] = defaultdict(dict)
        self.appends: list[tuple[str, date, int]] = []  # (table, partition, rows) per call

    def replace_partition(
        self,
        table: RawTable,
        partition: date,
        columns: Sequence[str],
        rows: Iterable[Sequence[Any]],
    ) -> int:
        self.tables[table][partition] = [dict(zip(columns, r, strict=True)) for r in rows]
        return len(self.tables[table][partition])

    def append(
        self,
        table: RawTable,
        partition: date,
        columns: Sequence[str],
        rows: Sequence[Sequence[Any]],
    ) -> int:
        self.tables[table].setdefault(partition, []).extend(
            dict(zip(columns, r, strict=True)) for r in rows
        )
        self.appends.append((table, partition, len(rows)))
        return len(rows)

    def latest_partition(self, table: RawTable, on_or_before: date) -> date | None:
        dates = [d for d in self.tables[table] if d <= on_or_before]
        return max(dates, default=None)

    def read_partition(
        self, table: RawTable, partition: date, columns: Sequence[str]
    ) -> list[dict[str, Any]]:
        return [{c: r.get(c) for c in columns} for r in self.tables[table].get(partition, [])]

    def latest_tmdb_refs(self, before: date) -> dict[str, TmdbRef]:
        refs: dict[str, TmdbRef] = {}
        for day in sorted(d for d in self.tables["raw_tmdb_titles"] if d < before):
            for r in self.tables["raw_tmdb_titles"][day]:
                media: MediaType = r["media_type"]
                refs[r["lookup_imdb_id"]] = TmdbRef(media, r["tmdb_id"])
        return refs


class RecordingPublisher:
    def __init__(self) -> None:
        self.published: list[TitleChanged] = []
        self.flushed = 0
        self._pending = 0

    def publish(self, event: TitleChanged) -> None:
        self.published.append(event)
        self._pending += 1

    def flush(self) -> int:
        done, self._pending = self._pending, 0
        self.flushed += done
        return done
