import polars as pl

from katalogi.ingest.imdb import finnish_akas, select_candidates


def basics() -> pl.LazyFrame:
    return pl.LazyFrame(
        {
            "tconst": ["tt01", "tt02", "tt03", "tt04", "tt05", "tt06"],
            "titleType": ["movie", "tvSeries", "tvEpisode", "movie", "movie", "tvMiniSeries"],
            "isAdult": ["0", "0", "0", "1", "0", "0"],
            "primaryTitle": ["A", "B", "C", "D", "E", "F"],
        }
    )


def ratings() -> pl.LazyFrame:
    return pl.LazyFrame(
        {
            "tconst": ["tt01", "tt02", "tt03", "tt04", "tt05", "tt06"],
            "averageRating": ["8.1", "9.0", "7.0", "6.0", "5.5", "8.8"],
            "numVotes": ["5000", "90000", "99999", "99999", "999", "1000"],
        }
    )


def test_keeps_only_movies_and_series_with_enough_votes_most_voted_first() -> None:
    result = select_candidates(basics(), ratings(), min_votes=1000, limit=0)

    # tt03 is an episode, tt04 is adult, tt05 has too few votes.
    assert result["tconst"].to_list() == ["tt02", "tt01", "tt06"]
    assert result["numVotes"].dtype == pl.Int64


def test_limit_keeps_the_most_voted() -> None:
    result = select_candidates(basics(), ratings(), min_votes=1000, limit=2)
    assert result["tconst"].to_list() == ["tt02", "tt01"]


def test_finnish_akas_only_for_candidates() -> None:
    akas = pl.LazyFrame(
        {
            "titleId": ["tt01", "tt01", "tt02", "tt99"],
            "region": ["FI", "SE", "FI", "FI"],
            "title": ["A suomeksi", "A på svenska", "B suomeksi", "Not in scope"],
        }
    )
    result = finnish_akas(akas, ["tt01", "tt02"])
    assert sorted(result["title"].to_list()) == ["A suomeksi", "B suomeksi"]
