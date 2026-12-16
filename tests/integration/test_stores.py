"""Round-trips against the real local databases. Run with `make up` then `make test-integration`."""

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime

import pymysql
import pytest
from pymongo import MongoClient

from katalogi.config import Settings
from katalogi.ingest.tmdb import COLUMNS as TMDB_COLUMNS
from katalogi.ingest.wikidata import COLUMNS as WIKIDATA_COLUMNS
from katalogi.serving.mongo import Document, MongoTitleRepository
from katalogi.sources.tmdb import TmdbRef
from katalogi.storage.mariadb import MariaDbStore
from tests.unit.api.test_api import SHAWSHANK

pytestmark = pytest.mark.integration

# A date no real run uses, so tests never touch pipeline data.
PARTITION = date(1900, 1, 1)
TEST_DATABASE = "katalogi_integration_test"


@pytest.fixture
def settings() -> Settings:
    return Settings()


@pytest.fixture
def store(settings: Settings) -> Iterator[MariaDbStore]:
    with MariaDbStore.connect(settings) as s:
        s.ensure_schema()
        yield s
        s.replace_partition("raw_wikidata_ids", PARTITION, WIKIDATA_COLUMNS, [])
        s.fetch_all("DELETE FROM raw_tmdb_titles WHERE ingest_date = %s", (PARTITION,))


@pytest.fixture
def repository(settings: Settings) -> Iterator[MongoTitleRepository]:
    client: MongoClient[Document] = MongoClient(settings.mongo_connection_uri(), tz_aware=True)
    yield MongoTitleRepository(client, TEST_DATABASE)
    client.drop_database(TEST_DATABASE)
    client.close()


def wikidata_rows(store: MariaDbStore) -> list[str]:
    rows = store.fetch_all(
        "SELECT wikidata_qid FROM raw_wikidata_ids WHERE ingest_date = %s ORDER BY wikidata_qid",
        (PARTITION,),
    )
    return [r["wikidata_qid"] for r in rows]


def test_replacing_a_partition_is_idempotent(store: MariaDbStore) -> None:
    rows = [("Q1", "tt0000001", 1, None, "US"), ("Q2", "tt0000002", None, 2, "")]

    store.replace_partition("raw_wikidata_ids", PARTITION, WIKIDATA_COLUMNS, rows)
    store.replace_partition("raw_wikidata_ids", PARTITION, WIKIDATA_COLUMNS, rows)
    assert wikidata_rows(store) == ["Q1", "Q2"]

    store.replace_partition("raw_wikidata_ids", PARTITION, WIKIDATA_COLUMNS, rows[:1])
    assert wikidata_rows(store) == ["Q1"]
    assert store.latest_partition("raw_wikidata_ids", PARTITION) == PARTITION


def test_failed_replace_keeps_the_previous_rows(store: MariaDbStore) -> None:
    store.replace_partition(
        "raw_wikidata_ids", PARTITION, WIKIDATA_COLUMNS, [("Q1", "tt1", 1, None, "")]
    )

    with pytest.raises(pymysql.err.IntegrityError):  # imdb_id is NOT NULL
        store.replace_partition(
            "raw_wikidata_ids", PARTITION, WIKIDATA_COLUMNS, [("Q9", None, 1, None, "")]
        )

    assert wikidata_rows(store) == ["Q1"]


def test_tmdb_append_overwrites_by_key_and_stores_payload_as_json(store: MariaDbStore) -> None:
    fetched = datetime(2026, 12, 15)

    def row(title: str) -> tuple[object, ...]:
        return ("movie", 278, "tt0111161", {"title": title}, fetched)

    store.append("raw_tmdb_titles", PARTITION, TMDB_COLUMNS, [row("old")])
    store.append("raw_tmdb_titles", PARTITION, TMDB_COLUMNS, [row("new")])

    rows = store.read_partition("raw_tmdb_titles", PARTITION, ("payload",))
    assert [json.loads(r["payload"])["title"] for r in rows] == ["new"]
    refs = store.latest_tmdb_refs(before=date(1900, 1, 2))
    assert refs["tt0111161"] == TmdbRef("movie", 278)


def test_mongo_upsert_is_idempotent_and_lookups_work(repository: MongoTitleRepository) -> None:
    repository.ensure_indexes()
    repository.upsert_many([SHAWSHANK])
    repository.upsert_many([SHAWSHANK])

    assert repository.count() == 1
    stored = repository.get(SHAWSHANK.katalogi_id)
    assert stored == SHAWSHANK
    assert stored is not None and stored.lineage.updated_at.tzinfo is not None
    assert repository.get_by_external("imdb", "tt0111161") == SHAWSHANK
    assert repository.get_by_external("tmdb_movie", "278") == SHAWSHANK
    assert repository.get_by_external("tmdb_tv", "278") is None
    repository.ping()


def test_updated_at_round_trips_in_utc(repository: MongoTitleRepository) -> None:
    repository.upsert_many([SHAWSHANK])
    stored = repository.get(SHAWSHANK.katalogi_id)
    assert stored is not None
    assert stored.lineage.updated_at == datetime(2026, 12, 15, tzinfo=UTC)


def test_tmdb_update_applies_only_when_newer_than_the_record(
    repository: MongoTitleRepository,
) -> None:
    repository.upsert_many([SHAWSHANK])  # updated_at 2026-12-15 00:00 UTC
    newer, older = datetime(2026, 12, 16, 3, tzinfo=UTC), datetime(2026, 12, 14, tzinfo=UTC)

    assert repository.apply_tmdb_update("movie", 278, newer, {"title.en": "New"})
    assert not repository.apply_tmdb_update("movie", 278, older, {"title.en": "Old"})
    assert not repository.apply_tmdb_update("movie", 278, newer, {"title.en": "Replay"})
    assert not repository.apply_tmdb_update("series", 278, newer, {"title.en": "Wrong type"})

    stored = repository.get(SHAWSHANK.katalogi_id)
    assert stored is not None
    assert (stored.title.en, stored.lineage.updated_at) == ("New", newer)
    assert stored.title.original == SHAWSHANK.title.original
