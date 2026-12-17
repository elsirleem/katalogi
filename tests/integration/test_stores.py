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
from katalogi.models import (
    Availability,
    ExternalIds,
    GoldenTitle,
    Rating,
    Ratings,
    TitleNames,
)
from katalogi.serving.mongo import (
    Document,
    MongoTitleRepository,
    Neighbour,
    Position,
    TitleFilter,
)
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


def listed(
    repository: MongoTitleRepository, title_filter: TitleFilter, page_size: int = 100
) -> list[str]:
    """Every katalogi_id the filter matches, walking the pages the way the API does."""
    ids: list[str] = []
    after: Position | None = None
    while page := repository.list_titles(title_filter, after, page_size):
        ids += [t.katalogi_id for t in page]
        after = Position.of(page[-1])
    return ids


def title(n: int, votes: int | None, **fields: object) -> GoldenTitle:
    """A test title with its own ids, no providers unless given, and `votes` IMDb votes."""
    imdb = Rating(score=7.5, votes=votes) if votes is not None else None
    own: dict[str, object] = {
        "katalogi_id": f"kt_{n:016x}",
        "ids": ExternalIds(imdb=f"tt{n:07d}", tmdb=n, wikidata=None),
        "ratings": Ratings(imdb=imdb),
        "availability_fi": [],
    }
    return SHAWSHANK.model_copy(update=own | fields)


@pytest.fixture
def catalogue(repository: MongoTitleRepository) -> MongoTitleRepository:
    repository.ensure_indexes()
    repository.replace_catalogue(
        [
            title(
                1,
                500,
                type="series",
                year=2015,
                genres=["Crime", "Drama"],
                title=TitleNames(original="Bron/Broen", en="The Bridge", fi="Silta"),
                availability_fi=[
                    Availability(provider="Netflix", type="rent"),
                    Availability(provider="Viaplay", type="flatrate"),
                ],
            ),
            title(
                2,
                900,
                year=1994,
                genres=["Drama"],
                title=TitleNames(
                    original="The Shawshank Redemption", fi="Rita Hayworth - avain pakoon"
                ),
                availability_fi=[
                    Availability(provider="Netflix", type="flatrate"),
                    Availability(provider="Netflix", type="buy"),
                ],
            ),
            title(
                3,
                900,
                year=2008,
                genres=["Action", "Crime"],
                title=TitleNames(original="The Dark Knight", fi="Yön ritari"),
            ),
            title(4, None, year=1950, genres=["Drama"], title=TitleNames(original="Unvoted")),
            title(
                5,
                100,
                year=2003,
                genres=["Comedy"],
                title=TitleNames(original="Mies vailla menneisyyttä"),
            ),
        ]
    )
    return repository


def kt(*ns: int) -> list[str]:
    return [f"kt_{n:016x}" for n in ns]


@pytest.mark.parametrize("page_size", [1, 2, 3, 100])
def test_pages_list_every_title_once_most_voted_first(
    catalogue: MongoTitleRepository, page_size: int
) -> None:
    # Ties on votes go to the lower katalogi_id; titles without votes come last.
    assert listed(catalogue, TitleFilter(), page_size) == kt(2, 3, 1, 5, 4)


@pytest.mark.parametrize(
    ("title_filter", "expected"),
    [
        (TitleFilter(q="shawshank"), kt(2)),
        (TitleFilter(q="RITA hayworth"), kt(2)),  # Finnish title, any case
        (TitleFilter(q="yon"), kt(3)),  # "Yön": accents ignored
        (TitleFilter(q="menneisyytta"), kt(5)),
        (TitleFilter(q="dark nonexistent"), []),  # every word must match
        (TitleFilter(q="the"), kt(2, 3, 1)),  # no stop words: "the" is a word like any other
        (TitleFilter(type="series"), kt(1)),
        (TitleFilter(year_from=2000), kt(3, 1, 5)),
        (TitleFilter(year_from=1990, year_to=2010), kt(2, 3, 5)),
        (TitleFilter(genre="Crime"), kt(3, 1)),
        (TitleFilter(genre="Drama", year_to=2000), kt(2, 4)),
        (TitleFilter(available=True), kt(2, 1)),
        (TitleFilter(provider="Netflix", available=True), kt(2, 1)),
        # Same offer: title 1 is on Netflix to rent and on Viaplay in a subscription.
        (TitleFilter(provider="Netflix", availability="flatrate", available=True), kt(2)),
        (TitleFilter(availability="flatrate", available=True), kt(2, 1)),
        (TitleFilter(provider="netflix", available=True), []),  # names are exact
    ],
)
def test_list_filters_match_in_mongodb(
    catalogue: MongoTitleRepository, title_filter: TitleFilter, expected: list[str]
) -> None:
    assert listed(catalogue, title_filter, page_size=2) == expected


def test_list_returns_summaries(catalogue: MongoTitleRepository) -> None:
    [first] = catalogue.list_titles(TitleFilter(q="shawshank"), None, 10)
    assert first.title.fi == "Rita Hayworth - avain pakoon"
    assert first.availability_fi[0].provider == "Netflix"


def test_providers_count_each_title_once(catalogue: MongoTitleRepository) -> None:
    providers = [(p.provider, p.titles) for p in catalogue.providers()]
    assert providers == [("Netflix", 2), ("Viaplay", 1)]


def test_indexes_are_created_once_in_one_call(repository: MongoTitleRepository) -> None:
    repository.ensure_indexes()
    repository.ensure_indexes()  # again, as every API start does: nothing changes

    names = {index["name"] for index in repository._titles.list_indexes()}
    assert {
        "ids.imdb_1",
        "type_1_ids.tmdb_1",
        "ids.wikidata_1",
        "list_order",
        "title_text",
    } <= names


def test_neighbours_are_written_with_the_records_and_survive_a_tmdb_update(
    repository: MongoTitleRepository,
) -> None:
    near = [Neighbour("kt_0000000000000003", 0.92), Neighbour("kt_0000000000000001", 0.8)]

    repository.replace_catalogue([title(2, 900), title(5, 100)], {title(2, 900).katalogi_id: near})

    assert repository.similar("kt_0000000000000002") == near
    assert repository.similar("kt_0000000000000005") == []  # no neighbours yet
    assert repository.similar("kt_00000000000000ff") is None  # no such title

    # serving-sync's partial updates leave the neighbours alone.
    repository.apply_tmdb_update("movie", 2, datetime(2027, 1, 1, tzinfo=UTC), {"title.en": "X"})
    assert repository.similar("kt_0000000000000002") == near


def test_replacing_the_catalogue_removes_titles_the_build_dropped(
    repository: MongoTitleRepository,
) -> None:
    repository.replace_catalogue([title(n, 100) for n in range(1, 11)])

    written, removed = repository.replace_catalogue([title(n, 100) for n in range(1, 10)])

    assert (written, removed) == (9, ["kt_000000000000000a"])
    assert repository.count() == 9
    # Running the same build again changes nothing.
    assert repository.replace_catalogue([title(n, 100) for n in range(1, 10)]) == (9, [])


def test_a_build_that_would_remove_too_much_is_refused(repository: MongoTitleRepository) -> None:
    repository.replace_catalogue([title(n, 100) for n in range(1, 11)])

    with pytest.raises(RuntimeError, match="remove 2 of 10"):
        repository.replace_catalogue([title(n, 100) for n in range(1, 9)], max_removed_fraction=0.1)

    assert repository.count() == 10  # upserted, nothing removed


def test_summaries_keep_the_order_asked_for(catalogue: MongoTitleRepository) -> None:
    summaries = catalogue.summaries(["kt_0000000000000005", "kt_00000000000000ff", *kt(1)])
    assert [t.katalogi_id for t in summaries] == [*kt(5), *kt(1)]
