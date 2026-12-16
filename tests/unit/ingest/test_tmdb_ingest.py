import json
from typing import Any, cast

from katalogi.ingest.tmdb import Todo, fetch, plan
from katalogi.sources.tmdb import MediaType, TmdbClient, TmdbRef
from tests.conftest import load_fixture


class FakeTmdb:
    def __init__(self, titles: dict[TmdbRef, dict[str, Any]], find: dict[str, list[TmdbRef]]):
        self.titles = titles
        self.find = find
        self.calls: list[str] = []

    def get_title(self, media: MediaType, tmdb_id: int) -> dict[str, Any] | None:
        self.calls.append(f"get {media}/{tmdb_id}")
        return self.titles.get(TmdbRef(media, tmdb_id))

    def find_by_imdb_id(self, imdb_id: str) -> list[TmdbRef]:
        self.calls.append(f"find {imdb_id}")
        return self.find.get(imdb_id, [])


SHAWSHANK = load_fixture("tmdb/movie_278.json")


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


def test_fetch_uses_wikidata_ref_without_find() -> None:
    client = FakeTmdb({TmdbRef("movie", 278): SHAWSHANK}, find={})

    row = fetch(cast(TmdbClient, client), Todo("tt0111161", "movie", TmdbRef("movie", 278)))

    assert row is not None
    media, tmdb_id, lookup_imdb_id, payload, _ = row
    assert (media, tmdb_id, lookup_imdb_id) == ("movie", 278, "tt0111161")
    assert json.loads(payload)["title"] == "The Shawshank Redemption"
    assert client.calls == ["get movie/278"]


def test_fetch_falls_back_to_find_when_wikidata_id_is_stale() -> None:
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
