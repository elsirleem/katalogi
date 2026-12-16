from katalogi.migration.fuzzy_check import Candidate, agreement


def test_counts_right_and_wrong_matches_and_where_the_two_matchers_disagree() -> None:
    truth = {("movie", 1): "tt1", ("movie", 2): "tt2", ("movie", 3): "tt3"}
    python = {
        ("movie", 1): Candidate("tt1", 0.95),  # both right
        ("movie", 2): Candidate("tt2", 0.88),  # python accepts, sql is just below
        ("movie", 3): Candidate("tt9", 0.90),  # python links the wrong title
    }
    sql = {
        ("movie", 1): Candidate("tt1", 0.97),
        ("movie", 2): Candidate("tt2", 0.84),
        ("movie", 3): Candidate("tt9", 0.80),
    }

    result = agreement(truth, python, sql, threshold=0.85)

    assert (result.titles, result.same_decision) == (3, 1)
    assert (result.python_correct, result.sql_correct) == (2, 1)
    assert (result.python_wrong, result.sql_wrong) == (1, 0)
    assert [d["title"] for d in result.disagreements] == [["movie", 2], ["movie", 3]]


def test_no_candidate_is_never_accepted() -> None:
    assert Candidate(None, None).accepted(0.0) is None
    assert Candidate("tt1", 0.5).accepted(0.85) is None
    assert Candidate("tt1", 0.85).accepted(0.85) == "tt1"
