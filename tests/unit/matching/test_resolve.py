from katalogi.matching.records import ImdbTitle, TmdbTitle
from katalogi.matching.resolve import resolve
from katalogi.sources.wikidata import WikidataIds

SHAWSHANK = ImdbTitle("tt0111161", "movie", "The Shawshank Redemption", year=1994, runtime_min=142)
BREAKING_BAD = ImdbTitle("tt0903747", "series", "Breaking Bad", year=2008, runtime_min=45)
AMELIE = ImdbTitle("tt0211915", "movie", "Amélie", year=2001, runtime_min=122)
NO_TMDB = ImdbTitle("tt0000001", "movie", "Only on IMDb", year=1950)


def run(
    imdb: list[ImdbTitle], tmdb: list[TmdbTitle], wikidata: list[WikidataIds] | None = None
) -> tuple[dict[str, tuple[str, str, float]], dict[str, str]]:
    matches, rejects = resolve(imdb, tmdb, wikidata or [], min_confidence=0.85)
    by_imdb: dict[str, tuple[str, str, float]] = {
        m.imdb.imdb_id: (m.tmdb.ref, m.method, m.confidence) for m in matches
    }
    reasons = {r.source_id: r.reason for r in rejects}
    return by_imdb, reasons


def test_tmdb_external_id_wins_and_wikidata_fills_gaps() -> None:
    matches, rejects = run(
        [SHAWSHANK, BREAKING_BAD, NO_TMDB],
        [
            TmdbTitle("movie", 278, imdb_id="tt0111161", title_en="The Shawshank Redemption"),
            TmdbTitle("tv", 1396, imdb_id=None, title_en="Breaking Bad"),
        ],
        [WikidataIds("Q1079", "tt0903747", tmdb_tv_id=1396)],
    )

    assert matches == {
        "tt0111161": ("movie:278", "tmdb_external_id", 1.0),
        "tt0903747": ("tv:1396", "wikidata_id", 1.0),
    }
    assert rejects == {"tt0000001": "no_tmdb_match"}


def test_fuzzy_fallback_when_no_id_links() -> None:
    matches, rejects = run(
        [AMELIE],
        [TmdbTitle("movie", 194, title_en="Amelie", year=2001, runtime_min=122)],
    )
    assert matches["tt0211915"][:2] == ("movie:194", "fuzzy")
    assert rejects == {}


def test_low_confidence_and_impossible_matches_are_rejected() -> None:
    matches, rejects = run(
        [AMELIE],
        [
            TmdbTitle("movie", 1, title_en="A Completely Different Film", year=2001),
            TmdbTitle("movie", 2, title_en="Amelie", year=1970),
        ],
    )
    assert matches == {}
    assert rejects == {
        "movie:1": "low_confidence",
        "movie:2": "no_candidate",
        "tt0211915": "no_tmdb_match",
    }


def test_each_imdb_title_is_linked_once_and_types_must_agree() -> None:
    matches, rejects = run(
        [SHAWSHANK, BREAKING_BAD],
        [
            TmdbTitle("movie", 278, imdb_id="tt0111161"),
            TmdbTitle("movie", 9999, imdb_id="tt0111161"),  # second claim on the same film
            TmdbTitle("movie", 5, imdb_id="tt0903747"),  # a movie pointing at a series
        ],
    )
    assert list(matches) == ["tt0111161"]
    assert rejects == {
        "movie:9999": "duplicate_link",
        "movie:5": "type_mismatch",
        "tt0903747": "no_tmdb_match",
    }
