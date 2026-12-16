from datetime import UTC, datetime

from katalogi.matching.golden import build_golden, katalogi_id
from katalogi.matching.records import ImdbTitle, parse_tmdb
from katalogi.matching.resolve import Match
from katalogi.sources.wikidata import WikidataIds
from tests.conftest import load_fixture

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def test_katalogi_id_is_stable_and_prefers_imdb() -> None:
    assert katalogi_id(imdb_id="tt0111161") == katalogi_id(imdb_id="tt0111161")
    assert katalogi_id(imdb_id="tt0111161") != katalogi_id(imdb_id="tt0111162")
    assert katalogi_id(imdb_id="tt0111161", tmdb_ref="movie:278") == katalogi_id(
        imdb_id="tt0111161"
    )
    assert katalogi_id(tmdb_ref="movie:278").startswith("kt_")


def test_golden_record_follows_field_precedence() -> None:
    imdb = ImdbTitle(
        "tt0111161",
        "movie",
        "The Shawshank Redemption",
        original_title="The Shawshank Redemption",
        year=1994,
        runtime_min=142,
        genres=("Drama",),
        rating=9.3,
        votes=3_000_000,
        title_fi="IMDb Finnish title (should lose to TMDB)",
    )
    tmdb = parse_tmdb("movie", load_fixture("tmdb/movie_278.json"))
    wikidata = WikidataIds("Q172241", "tt0111161", tmdb_movie_id=278, countries=("US",))

    g = build_golden(Match(imdb, tmdb, "tmdb_external_id", 1.0), wikidata, NOW)

    assert g.katalogi_id == katalogi_id(imdb_id="tt0111161")
    assert (g.ids.imdb, g.ids.tmdb, g.ids.wikidata) == ("tt0111161", 278, "Q172241")
    assert g.title.fi == "Rita Hayworth - avain pakoon"  # TMDB fi-FI wins
    assert (g.year, g.runtime_min, g.genres, g.countries) == (1994, 142, ["Drama"], ["US"])
    assert g.overview.fi is not None and not g.overview.fi_ai_generated
    assert g.ratings.imdb is not None and g.ratings.imdb.score == 9.3
    assert g.ratings.tmdb is not None and g.ratings.tmdb.votes == tmdb.votes  # never merged
    assert any(a.provider == "Viaplay" for a in g.availability_fi)
    assert g.match.method == "tmdb_external_id"
    assert g.lineage.sources == ["imdb", "tmdb", "wikidata"]


def test_finnish_title_falls_back_to_imdb_aka() -> None:
    imdb = ImdbTitle("tt0903747", "series", "Breaking Bad", year=2008, title_fi="Breaking Bad FI")
    tmdb = parse_tmdb("tv", load_fixture("tmdb/tv_1396.json"))  # empty Finnish name

    g = build_golden(Match(imdb, tmdb, "wikidata_id", 1.0), None, NOW)

    assert g.title.fi == "Breaking Bad FI"
    assert g.countries == list(tmdb.origin_countries)  # no Wikidata: TMDB's countries
    assert g.lineage.sources == ["imdb", "tmdb"]
