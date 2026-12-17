import pytest

from katalogi.serving.mongo import Position, TitleFilter, list_query, search_phrase

AFTER_ID = "kt_0000000000000001"


def test_no_filters_match_everything() -> None:
    assert list_query(TitleFilter(), None) == {}


@pytest.mark.parametrize(
    ("q", "phrase"),
    [
        ("Shawshank", '"Shawshank"'),
        ("  dark   knight ", '"dark" "knight"'),
        ('say "hello"', '"say" "hello"'),  # a caller's quotes can't open a phrase of their own
        ('"', ""),
    ],
)
def test_search_requires_every_word(q: str, phrase: str) -> None:
    assert search_phrase(q) == phrase


def test_a_query_of_only_quotes_is_no_filter() -> None:
    assert list_query(TitleFilter(q='""'), None) == {}


def test_filters_combine_with_and() -> None:
    query = list_query(
        TitleFilter(q="knight", type="movie", year_from=2000, year_to=2010, genre="Action"), None
    )
    assert query == {
        "$and": [
            {"$text": {"$search": '"knight"'}},
            {"type": "movie"},
            {"year": {"$gte": 2000, "$lte": 2010}},
            {"genres": "Action"},
        ]
    }


def test_an_open_year_range_has_one_bound() -> None:
    assert list_query(TitleFilter(year_to=1950), None) == {"year": {"$lte": 1950}}


def test_provider_and_type_must_hold_for_the_same_offer() -> None:
    # Netflix to rent and Viaplay in a subscription is not "Netflix in a subscription".
    query = list_query(
        TitleFilter(provider="Netflix", availability="flatrate", available=True), None
    )
    assert query == {"availability_fi": {"$elemMatch": {"provider": "Netflix", "type": "flatrate"}}}


def test_available_alone_means_on_any_provider() -> None:
    assert list_query(TitleFilter(available=True), None) == {"availability_fi.0": {"$exists": True}}


def test_next_page_starts_after_the_last_position() -> None:
    query = list_query(TitleFilter(), Position(1000, AFTER_ID))
    assert query == {
        "$or": [
            {"ratings.imdb.votes": {"$lt": 1000}},
            {"ratings.imdb.votes": 1000, "_id": {"$gt": AFTER_ID}},
            {"ratings.imdb.votes": None},  # no votes: sorted after every voted title
        ]
    }


def test_after_a_title_without_votes_only_unvoted_titles_follow() -> None:
    query = list_query(TitleFilter(type="series"), Position(None, AFTER_ID))
    assert query == {
        "$and": [{"type": "series"}, {"ratings.imdb.votes": None, "_id": {"$gt": AFTER_ID}}]
    }
