"""Stress-test both fuzzy matchers on real titles, to bound how far the two builds can drift.

Every TMDB title is matched as if it had no id link: in Python with FuzzyIndex over the local
raw data, and in BigQuery with the dbt analysis fuzzy_stress_test. The id links tell us the
right answer, so this shows how often each matcher is right, and how often they disagree.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from google.cloud import bigquery

from katalogi.matching.fuzzy import FuzzyIndex
from katalogi.matching.records import ImdbTitle, TmdbTitle

COMPILED_SQL = Path("dbt/target/compiled/katalogi/analyses/fuzzy_stress_test.sql")
MAX_DISAGREEMENTS = 25

Key = tuple[str, int]  # (media_type, tmdb_id)


@dataclass(frozen=True)
class Candidate:
    imdb_id: str | None
    score: float | None

    def accepted(self, threshold: float) -> str | None:
        """The IMDb id this candidate links to, if its score clears the threshold."""
        if self.imdb_id is None or self.score is None or self.score < threshold:
            return None
        return self.imdb_id


@dataclass
class FuzzyAgreement:
    threshold: float
    titles: int = 0
    python_correct: int = 0
    sql_correct: int = 0
    python_wrong: int = 0
    sql_wrong: int = 0
    same_decision: int = 0
    disagreements: list[dict[str, Any]] = field(default_factory=list)


def agreement(
    truth: Mapping[Key, str | None],
    python: Mapping[Key, Candidate],
    sql: Mapping[Key, Candidate],
    threshold: float,
) -> FuzzyAgreement:
    result = FuzzyAgreement(threshold=threshold)
    for key in sorted(python.keys() & sql.keys()):
        right = truth.get(key)
        py, sq = python[key].accepted(threshold), sql[key].accepted(threshold)
        result.titles += 1
        result.python_correct += right is not None and py == right
        result.sql_correct += right is not None and sq == right
        result.python_wrong += py is not None and right is not None and py != right
        result.sql_wrong += sq is not None and right is not None and sq != right
        if py == sq:
            result.same_decision += 1
        elif len(result.disagreements) < MAX_DISAGREEMENTS:
            result.disagreements.append(
                {
                    "title": list(key),
                    "truth": right,
                    "python": vars(python[key]),
                    "sql": vars(sql[key]),
                }
            )
    return result


def python_candidates(imdb: list[ImdbTitle], tmdb: list[TmdbTitle]) -> dict[Key, Candidate]:
    index = FuzzyIndex(imdb)
    found: dict[Key, Candidate] = {}
    for t in tmdb:
        best, score = index.best_match(t)
        found[(t.media, t.tmdb_id)] = Candidate(best.imdb_id if best else None, score)
    return found


def sql_candidates(
    client: bigquery.Client, sql: str
) -> tuple[dict[Key, Candidate], dict[Key, str | None]]:
    """The analysis's best candidate per title, and the id-linked IMDb id (the truth)."""
    candidates: dict[Key, Candidate] = {}
    truth: dict[Key, str | None] = {}
    for row in client.query(sql).result():
        key = (row["media_type"], row["tmdb_id"])
        candidates[key] = Candidate(row["best_candidate"], row["score"])
        truth[key] = row["linked_imdb_id"]
    return candidates, truth
