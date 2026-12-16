"""Cloud raw store: files in the GCS raw zone, loaded into partitioned BigQuery tables.

Every write first lands as a gzipped newline-delimited JSON file under
``raw/{source}/{date}/`` in the bucket (the raw zone, never edited afterwards), then a
BigQuery load job copies it into that date's partition of the matching table in the
``raw`` dataset. Load jobs are free. Queries filter on the partition column, so they read
only the dates and columns they need.
"""

import gzip
import io
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Self, cast

import google.cloud.storage as storage  # untyped: see [tool.mypy] overrides
from google.cloud import bigquery

from katalogi.config import Settings
from katalogi.sources.tmdb import MediaType, TmdbRef
from katalogi.storage.base import (
    PARTITION_COLUMN,
    RAW_TABLES,
    RawTable,
    check_identifiers,
    to_json_text,
)


@dataclass(frozen=True)
class CloudTable:
    source: str  # folder in the raw zone: imdb, wikidata, tmdb
    table_id: str  # table in the raw BigQuery dataset
    file_stem: str  # file name in the raw zone


CLOUD_TABLES: dict[RawTable, CloudTable] = {
    "raw_imdb_title_basics": CloudTable("imdb", "imdb_title_basics", "title_basics"),
    "raw_imdb_title_ratings": CloudTable("imdb", "imdb_title_ratings", "title_ratings"),
    "raw_imdb_title_akas": CloudTable("imdb", "imdb_title_akas", "title_akas_fi"),
    "raw_wikidata_ids": CloudTable("wikidata", "wikidata_ids", "ids"),
    "raw_tmdb_titles": CloudTable("tmdb", "tmdb_titles", "titles"),
}


def object_name(table: CloudTable, partition: date, suffix: str = "") -> str:
    return f"raw/{table.source}/{partition.isoformat()}/{table.file_stem}{suffix}.ndjson.gz"


def to_ndjson_gz(
    partition: date, columns: Sequence[str], rows: Iterable[Sequence[Any]]
) -> tuple[bytes, int]:
    """Rows as gzipped JSON lines, each with the partition date. Returns (bytes, row count)."""
    buffer = io.BytesIO()
    count = 0
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0) as gz:  # mtime=0: same rows, same bytes
        for row in rows:
            record = {PARTITION_COLUMN: partition, **dict(zip(columns, row, strict=True))}
            gz.write(to_json_text(record).encode() + b"\n")
            count += 1
    return buffer.getvalue(), count


class GcpRawStore:
    def __init__(self, bq: bigquery.Client, bucket: storage.Bucket, dataset: str) -> None:
        self._bq = bq
        self._bucket = bucket
        self._dataset = f"{bq.project}.{dataset}"

    @classmethod
    def connect(cls, settings: Settings) -> Self:
        bq = bigquery.Client(project=settings.gcp_project_id, location=settings.gcp_location)
        gcs = storage.Client(project=settings.gcp_project_id)
        return cls(bq, gcs.bucket(settings.raw_bucket), settings.bigquery_raw_dataset)

    # --- Writes ---

    def replace_partition(
        self,
        table: RawTable,
        partition: date,
        columns: Sequence[str],
        rows: Iterable[Sequence[Any]],
    ) -> int:
        target = self._target(table, columns)
        data, count = to_ndjson_gz(partition, columns, rows)
        if count == 0:  # nothing to load: just empty the partition
            self._query(
                f"DELETE FROM `{self._ref(target)}` WHERE {PARTITION_COLUMN} = @d",  # noqa: S608
                d=partition,
            )
            return 0
        name = object_name(target, partition)
        self._upload(name, data)
        self._load(name, target, partition, bigquery.WriteDisposition.WRITE_TRUNCATE)
        return count

    def append(
        self,
        table: RawTable,
        partition: date,
        columns: Sequence[str],
        rows: Sequence[Sequence[Any]],
    ) -> int:
        if not rows:
            return 0
        target = self._target(table, columns)
        data, count = to_ndjson_gz(partition, columns, rows)
        suffix = f"-{datetime.now(UTC):%H%M%S}-{uuid.uuid4().hex[:8]}"  # one file per batch
        name = object_name(target, partition, suffix)
        self._upload(name, data)
        self._load(name, target, partition, bigquery.WriteDisposition.WRITE_APPEND)
        return count

    # --- Reads ---

    def latest_partition(self, table: RawTable, on_or_before: date) -> date | None:
        target = self._target(table)
        rows = self._query(
            f"SELECT MAX({PARTITION_COLUMN}) AS d FROM `{self._ref(target)}` "  # noqa: S608
            f"WHERE {PARTITION_COLUMN} <= @d",
            d=on_or_before,
        )
        return cast(date | None, rows[0]["d"]) if rows else None

    def read_partition(
        self, table: RawTable, partition: date, columns: Sequence[str]
    ) -> list[dict[str, Any]]:
        target = self._target(table, columns)
        return self._query(
            f"SELECT {', '.join(columns)} FROM `{self._ref(target)}` "  # noqa: S608
            f"WHERE {PARTITION_COLUMN} = @d",
            d=partition,
        )

    def latest_tmdb_refs(self, before: date) -> dict[str, TmdbRef]:
        target = self._target("raw_tmdb_titles")
        rows = self._query(
            f"""SELECT lookup_imdb_id, media_type, tmdb_id
            FROM `{self._ref(target)}`
            WHERE {PARTITION_COLUMN} < @d AND lookup_imdb_id IS NOT NULL
            QUALIFY ROW_NUMBER() OVER (
                PARTITION BY lookup_imdb_id ORDER BY {PARTITION_COLUMN} DESC, fetched_at DESC
            ) = 1""",  # noqa: S608
            d=before,
        )
        return {
            r["lookup_imdb_id"]: TmdbRef(cast(MediaType, r["media_type"]), int(r["tmdb_id"]))
            for r in rows
        }

    # --- Plumbing ---

    def _target(self, table: RawTable, columns: Sequence[str] = ()) -> CloudTable:
        check_identifiers(table, columns, RAW_TABLES)
        return CLOUD_TABLES[table]

    def _ref(self, target: CloudTable) -> str:
        return f"{self._dataset}.{target.table_id}"

    def _upload(self, name: str, data: bytes) -> None:
        self._bucket.blob(name).upload_from_string(data, content_type="application/gzip")

    def _load(self, name: str, target: CloudTable, partition: date, disposition: str) -> None:
        config = bigquery.LoadJobConfig(
            source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
            write_disposition=disposition,
        )
        # The $YYYYMMDD decorator limits WRITE_TRUNCATE to this one partition.
        destination = f"{self._ref(target)}${partition:%Y%m%d}"
        uri = f"gs://{self._bucket.name}/{name}"
        self._bq.load_table_from_uri(uri, destination, job_config=config).result()

    def _query(self, sql: str, **params: date) -> list[dict[str, Any]]:
        config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter(name, "DATE", value) for name, value in params.items()
            ]
        )
        return [dict(row.items()) for row in self._bq.query(sql, job_config=config).result()]

    def close(self) -> None:
        self._bq.close()  # type: ignore[no-untyped-call]

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
