from katalogi.matching.records import imdb_title_from_row, parse_tmdb, pick_finnish_aka
from katalogi.models import Availability
from tests.conftest import load_fixture


def test_parse_tmdb_movie() -> None:
    t = parse_tmdb("movie", load_fixture("tmdb/movie_278.json"))

    assert (t.media, t.tmdb_id, t.imdb_id, t.type) == ("movie", 278, "tt0111161", "movie")
    assert t.title_en == "The Shawshank Redemption"
    assert t.title_fi == "Rita Hayworth - avain pakoon"
    assert t.overview_fi is not None and t.overview_fi.startswith("Nuori ja menestyksekäs")
    assert (t.year, t.runtime_min) == (1994, 142)
    assert [d.name for d in t.directors] == ["Frank Darabont"]
    assert t.top_cast[0].name == "Tim Robbins"
    assert len(t.top_cast) == 10
    assert Availability(provider="Viaplay", type="flatrate") in t.availability_fi
    assert {a.type for a in t.availability_fi} == {"flatrate", "rent", "buy"}
    assert t.votes is not None and t.votes > 0


def test_parse_tmdb_series_uses_creators_and_treats_empty_finnish_name_as_missing() -> None:
    t = parse_tmdb("tv", load_fixture("tmdb/tv_1396.json"))

    assert (t.type, t.imdb_id, t.title_en, t.year) == ("series", "tt0903747", "Breaking Bad", 2008)
    assert t.title_fi is None  # TMDB has a Finnish overview but an empty Finnish name
    assert t.overview_fi is not None
    assert [d.name for d in t.directors] == ["Vince Gilligan"]


def test_imdb_row_parsing() -> None:
    row = {
        "tconst": "tt0111161",
        "title_type": "movie",
        "primary_title": "The Shawshank Redemption",
        "original_title": "The Shawshank Redemption",
        "start_year": 1994,
        "runtime_minutes": 142,
        "genres": "Drama",
        "average_rating": "9.3",
        "num_votes": 3_000_000,
    }
    t = imdb_title_from_row(row, title_fi="Rita Hayworth - avain pakoon")
    assert t is not None
    assert (t.type, t.genres, t.rating, t.votes) == ("movie", ("Drama",), 9.3, 3_000_000)
    assert imdb_title_from_row({**row, "title_type": "tvEpisode"}) is None


def test_pick_finnish_aka_prefers_imdb_display_title() -> None:
    akas = [
        {"ordering": 3, "title": "Työnimi", "types": "working"},
        {"ordering": 7, "title": "Virallinen", "types": "imdbDisplay"},
    ]
    assert pick_finnish_aka(akas) == "Virallinen"
    assert pick_finnish_aka([]) is None
