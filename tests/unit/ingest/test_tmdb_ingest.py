from collections.abc import Iterator
from datetime import date, datetime
from typing import Any, cast

from katalogi.config import Settings
from katalogi.ingest import tmdb as tmdb_ingest
from katalogi.ingest.tmdb import Incremental, Todo, fetch, incremental_inputs, plan
from katalogi.sources.tmdb import MediaType, TmdbClient, TmdbRef
from tests.conftest import load_fixture
from tests.fakes import MemoryRawStore, RecordingPublisher


class FakeTmdb:
    def __init__(
        self,
        titles: dict[TmdbRef, dict[str, Any]],
        find: dict[str, list[TmdbRef]],
        changed: dict[MediaType, list[int]] | None = None,
    ):
        self.titles = titles
        self.find = find
        self.changed = changed or {}
        self.calls: list[str] = []

    def get_title(self, media: MediaType, tmdb_id: int) -> dict[str, Any] | None:
        self.calls.append(f"get {media}/{tmdb_id}")
        return self.titles.get(TmdbRef(media, tmdb_id))

    def find_by_imdb_id(self, imdb_id: str) -> list[TmdbRef]:
        self.calls.append(f"find {imdb_id}")
        return self.find.get(imdb_id, [])

    def changed_ids(self, media: MediaType, start: date, end: date) -> Iterator[int]:
        self.calls.append(f"changes {media} {start}..{end}")
        yield from self.changed.get(media, [])


SHAWSHANK = load_fixture("tmdb/movie_278.json")
BREAKING_BAD = load_fixture("tmdb/tv_1396.json")
DAY1, DAY2 = date(2026, 12, 15), date(2026, 12, 16)


def settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, tmdb_workers=2, **overrides)  # type: ignore[call-arg]


def store_with_scope() -> MemoryRawStore:
    store = MemoryRawStore()
    store.replace_partition(
        "raw_imdb_title_basics",
        DAY1,
        ("tconst", "title_type"),
        [("tt0111161", "movie"), ("tt0903747", "tvSeries")],
    )
    store.replace_partition(
        "raw_wikidata_ids",
        DAY1,
        ("wikidata_qid", "imdb_id", "tmdb_movie_id", "tmdb_tv_id"),
        [("Q172241", "tt0111161", 278, None)],
    )
    return store


def client_for_both(changed: dict[MediaType, list[int]] | None = None) -> FakeTmdb:
    return FakeTmdb(
        {TmdbRef("movie", 278): SHAWSHANK, TmdbRef("tv", 1396): BREAKING_BAD},
        find={"tt0903747": [TmdbRef("tv", 1396)]},
        changed=changed,
    )


# --- plan --------------------------------------------------------------------


def test_plan_skips_fetched_titles_and_uses_wikidata_when_media_agrees() -> None:
    candidates = [("tt0111161", "movie"), ("tt0903747", "tvSeries"), ("tt1", "movie")]
    refs = {
        "tt0111161": TmdbRef("movie", 278),
        "tt0903747": TmdbRef("movie", 999),  # wrong media: ignored, /find is used instead
    }

    todo = plan(candidates, refs, already_fetched={"tt1"})

    assert todo == [
        Todo("tt0111161", "movie", TmdbRef("movie", 278)),
        Todo("tt0903747", "tv", None),
    ]


def test_incremental_plan_refetches_only_changed_and_new_titles() -> None:
    candidates = [("tt1", "movie"), ("tt2", "movie"), ("tt3", "tvSeries")]
    incremental = Incremental(
        known={"tt1": TmdbRef("movie", 1), "tt2": TmdbRef("movie", 2)},
        changed={TmdbRef("movie", 2)},
    )

    todo = plan(candidates, {}, set(), incremental)

    # tt1 is unchanged, tt2 changed (known id reused), tt3 was never fetched.
    assert todo == [Todo("tt2", "movie", TmdbRef("movie", 2)), Todo("tt3", "tv", None)]


# --- fetch -------------------------------------------------------------------


def test_fetch_uses_known_ref_without_find() -> None:
    client = FakeTmdb({TmdbRef("movie", 278): SHAWSHANK}, find={})

    row = fetch(cast(TmdbClient, client), Todo("tt0111161", "movie", TmdbRef("movie", 278)))

    assert row is not None
    media, tmdb_id, lookup_imdb_id, payload, fetched_at = row
    assert (media, tmdb_id, lookup_imdb_id) == ("movie", 278, "tt0111161")
    assert payload["title"] == "The Shawshank Redemption"
    assert isinstance(fetched_at, datetime)
    assert client.calls == ["get movie/278"]


def test_fetch_falls_back_to_find_when_known_id_is_stale() -> None:
    client = FakeTmdb(
        {TmdbRef("movie", 278): SHAWSHANK},
        find={"tt0111161": [TmdbRef("tv", 5), TmdbRef("movie", 278)]},
    )

    row = fetch(cast(TmdbClient, client), Todo("tt0111161", "movie", TmdbRef("movie", 1)))

    assert row is not None
    assert client.calls == ["get movie/1", "find tt0111161", "get movie/278"]


def test_fetch_returns_none_when_tmdb_has_no_title() -> None:
    client = FakeTmdb({}, find={})
    assert fetch(cast(TmdbClient, client), Todo("tt7", "movie", None)) is None


# --- incremental inputs ------------------------------------------------------


def test_no_earlier_run_means_full_fetch() -> None:
    client = FakeTmdb({}, find={})
    assert incremental_inputs(MemoryRawStore(), cast(TmdbClient, client), DAY2) is None
    assert client.calls == []


def test_last_run_older_than_changes_window_means_full_fetch() -> None:
    store = MemoryRawStore()
    store.append("raw_tmdb_titles", date(2026, 12, 1), ("lookup_imdb_id",), [("tt1",)])
    client = FakeTmdb({}, find={})

    assert incremental_inputs(store, cast(TmdbClient, client), DAY2) is None


def test_changes_window_starts_at_the_last_run() -> None:
    store = MemoryRawStore()
    store.append(
        "raw_tmdb_titles",
        DAY1,
        ("media_type", "tmdb_id", "lookup_imdb_id"),
        [("movie", 278, "tt0111161")],
    )
    client = FakeTmdb({}, find={}, changed={"movie": [278, 5]})

    result = incremental_inputs(store, cast(TmdbClient, client), DAY2)

    assert result == Incremental(
        known={"tt0111161": TmdbRef("movie", 278)},
        changed={TmdbRef("movie", 278), TmdbRef("movie", 5)},
    )
    assert client.calls == [f"changes movie {DAY1}..{DAY2}", f"changes tv {DAY1}..{DAY2}"]


# --- run ---------------------------------------------------------------------


def test_run_saves_titles_then_publishes_one_event_each() -> None:
    store, publisher = store_with_scope(), RecordingPublisher()

    saved = tmdb_ingest.run(settings(), store, cast(TmdbClient, client_for_both()), DAY1, publisher)

    assert saved == 2
    rows = store.tables["raw_tmdb_titles"][DAY1]
    assert sorted((r["media_type"], r["tmdb_id"]) for r in rows) == [("movie", 278), ("tv", 1396)]
    assert {e.imdb_id: e.tmdb.title_en for e in publisher.published} == {
        "tt0111161": "The Shawshank Redemption",
        "tt0903747": "Breaking Bad",
    }
    assert publisher.flushed == 2
    assert all(e.ingest_date == DAY1 for e in publisher.published)


def test_rerunning_a_date_fetches_and_publishes_nothing_new() -> None:
    store, publisher = store_with_scope(), RecordingPublisher()
    tmdb_ingest.run(settings(), store, cast(TmdbClient, client_for_both()), DAY1, publisher)

    client = client_for_both()
    saved = tmdb_ingest.run(settings(), store, cast(TmdbClient, client), DAY1, publisher)

    assert saved == 0
    assert client.calls == []
    assert len(publisher.published) == 2


def test_incremental_run_refetches_only_what_changed() -> None:
    store = store_with_scope()
    tmdb_ingest.run(settings(), store, cast(TmdbClient, client_for_both()), DAY1)

    client = client_for_both(changed={"movie": [278]})
    publisher = RecordingPublisher()
    saved = tmdb_ingest.run(
        settings(tmdb_incremental=True), store, cast(TmdbClient, client), DAY2, publisher
    )

    assert saved == 1
    assert [c for c in client.calls if c.startswith(("get", "find"))] == ["get movie/278"]
    assert [e.tmdb_id for e in publisher.published] == [278]
