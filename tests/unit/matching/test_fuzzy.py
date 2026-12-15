import pytest

from katalogi.matching.fuzzy import FuzzyIndex, normalize_title, score
from katalogi.matching.records import ImdbTitle, TmdbTitle


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("The Shawshank Redemption", "shawshank redemption"),
        ("Amélie", "amelie"),
        ("Léon: The Professional", "leon the professional"),
        ("Se7en", "se7en"),
        ("A", "a"),  # a lone article is the whole title, not an article
        ("Mies, joka ei osannut sanoa EI!", "mies joka ei osannut sanoa ei"),
    ],
)
def test_normalize_title(raw: str, expected: str) -> None:
    assert normalize_title(raw) == expected


def imdb(**kwargs: object) -> ImdbTitle:
    defaults: dict[str, object] = {
        "imdb_id": "tt1",
        "type": "movie",
        "primary_title": "Amélie",
        "year": 2001,
        "runtime_min": 122,
    }
    return ImdbTitle(**{**defaults, **kwargs})  # type: ignore[arg-type]


def tmdb(**kwargs: object) -> TmdbTitle:
    defaults: dict[str, object] = {
        "media": "movie",
        "tmdb_id": 194,
        "title_en": "Amelie",
        "year": 2001,
        "runtime_min": 122,
    }
    return TmdbTitle(**{**defaults, **kwargs})  # type: ignore[arg-type]


def test_same_title_year_and_runtime_scores_one() -> None:
    assert score(tmdb(), imdb()) == pytest.approx(1.0)


@pytest.mark.parametrize(
    "tmdb_change",
    [
        {"media": "tv"},  # different type
        {"year": 2003},  # more than a year apart
        {"runtime_min": 140},  # more than 10 minutes apart
        {"year": None},  # nothing to compare
    ],
)
def test_hard_constraints_rule_out_a_match(tmdb_change: dict[str, object]) -> None:
    assert score(tmdb(**tmdb_change), imdb()) is None


def test_near_misses_score_lower() -> None:
    exact = score(tmdb(), imdb())
    off_by_a_year = score(tmdb(year=2002), imdb())
    different_title = score(tmdb(title_en="Amélie from Montmartre"), imdb())
    assert exact is not None and off_by_a_year is not None and different_title is not None
    assert exact > off_by_a_year
    assert exact > different_title


def test_index_finds_best_candidate_in_neighbouring_years() -> None:
    index = FuzzyIndex(
        [
            imdb(imdb_id="tt1", primary_title="Amélie", year=2001),
            imdb(imdb_id="tt2", primary_title="Amazing Grace", year=2001),
            imdb(imdb_id="tt3", primary_title="Amélie", year=1990),
        ]
    )
    best, best_score = index.best_match(tmdb(year=2002))
    assert best is not None and best.imdb_id == "tt1"
    assert best_score > 0.85
