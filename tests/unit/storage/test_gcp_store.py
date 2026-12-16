import gzip
import json
from datetime import date, datetime
from typing import Any, cast

import pytest
from google.cloud import bigquery

from katalogi.storage.base import RawTable
from katalogi.storage.gcp import GcpRawStore, to_ndjson_gz

DAY = date(2026, 12, 15)


class FakeJob:
    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self.rows = rows or []

    def result(self) -> list[dict[str, Any]]:
        return self.rows


class FakeBigQuery:
    project = "proj"

    def __init__(self, query_rows: list[dict[str, Any]] | None = None) -> None:
        self.query_rows = query_rows or []
        self.loads: list[tuple[str, str, str]] = []
        self.queries: list[tuple[str, list[tuple[str, Any]]]] = []

    def load_table_from_uri(
        self, uri: str, destination: str, job_config: bigquery.LoadJobConfig
    ) -> FakeJob:
        self.loads.append((uri, destination, str(job_config.write_disposition)))
        return FakeJob()

    def query(self, sql: str, job_config: bigquery.QueryJobConfig) -> FakeJob:
        params = [(p.name, p.value) for p in job_config.query_parameters]
        self.queries.append((sql, params))
        return FakeJob(self.query_rows)

    def close(self) -> None:
        pass


class FakeBlob:
    def __init__(self, bucket: "FakeBucket", name: str) -> None:
        self.bucket, self.name = bucket, name

    def upload_from_string(self, data: bytes, content_type: str) -> None:
        self.bucket.objects[self.name] = data


class FakeBucket:
    name = "raw-bucket"

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def blob(self, name: str) -> FakeBlob:
        return FakeBlob(self, name)


def make_store(query_rows: list[dict[str, Any]] | None = None) -> tuple[GcpRawStore, Any, Any]:
    bq, bucket = FakeBigQuery(query_rows), FakeBucket()
    return GcpRawStore(cast(bigquery.Client, bq), cast(Any, bucket), "raw"), bq, bucket


def lines(data: bytes) -> list[dict[str, Any]]:
    return [json.loads(line) for line in gzip.decompress(data).splitlines()]


def test_replace_partition_writes_raw_file_then_truncates_that_partition() -> None:
    store, bq, bucket = make_store()

    count = store.replace_partition(
        "raw_imdb_title_basics", DAY, ("tconst", "start_year"), [("tt1", 1994), ("tt2", None)]
    )

    assert count == 2
    name = "raw/imdb/2026-12-15/title_basics.ndjson.gz"
    assert lines(bucket.objects[name]) == [
        {"ingest_date": "2026-12-15", "tconst": "tt1", "start_year": 1994},
        {"ingest_date": "2026-12-15", "tconst": "tt2", "start_year": None},
    ]
    assert bq.loads == [
        (f"gs://raw-bucket/{name}", "proj.raw.imdb_title_basics$20261215", "WRITE_TRUNCATE")
    ]


def test_replacing_with_no_rows_empties_the_partition_without_a_load() -> None:
    store, bq, bucket = make_store()

    assert store.replace_partition("raw_wikidata_ids", DAY, ("imdb_id",), []) == 0

    assert bucket.objects == {} and bq.loads == []
    sql, params = bq.queries[0]
    assert sql.startswith("DELETE FROM `proj.raw.wikidata_ids` WHERE ingest_date = @d")
    assert params == [("d", DAY)]


def test_append_writes_one_file_per_batch_and_keeps_payload_as_json_object() -> None:
    store, bq, bucket = make_store()
    row = ("movie", 278, "tt0111161", {"title": "The Shawshank Redemption"}, datetime(2026, 12, 15))
    columns = ("media_type", "tmdb_id", "lookup_imdb_id", "payload", "fetched_at")

    store.append("raw_tmdb_titles", DAY, columns, [row])
    store.append("raw_tmdb_titles", DAY, columns, [row])

    names = sorted(bucket.objects)
    assert len(names) == 2 and all(n.startswith("raw/tmdb/2026-12-15/titles-") for n in names)
    record = lines(bucket.objects[names[0]])[0]
    assert record["payload"] == {"title": "The Shawshank Redemption"}  # an object, not a string
    assert record["fetched_at"] == "2026-12-15T00:00:00"
    assert {(dest, mode) for _, dest, mode in bq.loads} == {
        ("proj.raw.tmdb_titles$20261215", "WRITE_APPEND")
    }


def test_append_with_no_rows_does_nothing() -> None:
    store, bq, bucket = make_store()
    assert store.append("raw_tmdb_titles", DAY, ("tmdb_id",), []) == 0
    assert bucket.objects == {} and bq.loads == []


def test_reads_filter_on_the_partition_with_a_query_parameter() -> None:
    store, bq, _ = make_store(query_rows=[{"tconst": "tt1", "title_type": "movie"}])

    rows = store.read_partition("raw_imdb_title_basics", DAY, ("tconst", "title_type"))

    assert rows == [{"tconst": "tt1", "title_type": "movie"}]
    sql, params = bq.queries[0]
    assert "SELECT tconst, title_type FROM `proj.raw.imdb_title_basics`" in sql
    assert "WHERE ingest_date = @d" in sql
    assert params == [("d", DAY)]


def test_latest_partition_returns_none_for_an_empty_table() -> None:
    store, _, _ = make_store(query_rows=[{"d": None}])
    assert store.latest_partition("raw_tmdb_titles", DAY) is None


def test_latest_tmdb_refs_keeps_newest_fetch_per_imdb_id() -> None:
    store, bq, _ = make_store(
        query_rows=[{"lookup_imdb_id": "tt0111161", "media_type": "movie", "tmdb_id": 278}]
    )

    refs = store.latest_tmdb_refs(before=DAY)

    assert refs == {"tt0111161": ("movie", 278)}
    sql, params = bq.queries[0]
    assert "QUALIFY ROW_NUMBER()" in sql and params == [("d", DAY)]


@pytest.mark.parametrize(
    ("table", "columns"),
    [("match_rejects", ("source",)), ("raw_tmdb_titles", ("payload; DROP TABLE x",))],
)
def test_unknown_tables_and_bad_column_names_are_refused(table: str, columns: tuple[str]) -> None:
    store, _, _ = make_store()
    with pytest.raises(ValueError):
        store.read_partition(cast(RawTable, table), DAY, columns)


def test_same_rows_give_identical_bytes() -> None:
    first, _ = to_ndjson_gz(DAY, ("a",), [(1,), (2,)])
    second, _ = to_ndjson_gz(DAY, ("a",), [(1,), (2,)])
    assert first == second
