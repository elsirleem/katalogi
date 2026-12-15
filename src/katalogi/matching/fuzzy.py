"""Fuzzy fallback for titles with no shared id. Rules and weights: docs/adr/0002."""

import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable
from difflib import SequenceMatcher

from katalogi.matching.records import ImdbTitle, TmdbTitle

LEADING_ARTICLES = frozenset({"the", "a", "an"})
YEAR_TOLERANCE = 1
RUNTIME_TOLERANCE_MIN = 10
TITLE_WEIGHT, YEAR_WEIGHT, RUNTIME_WEIGHT = 0.8, 0.1, 0.1
_NON_WORD = re.compile(r"[\W_]+")


def normalize_title(title: str) -> str:
    """Lowercase, strip accents, punctuation and a leading article."""
    decomposed = unicodedata.normalize("NFKD", title)
    plain = "".join(c for c in decomposed if not unicodedata.combining(c)).lower()
    words = _NON_WORD.sub(" ", plain).split()
    if len(words) > 1 and words[0] in LEADING_ARTICLES:
        words = words[1:]
    return " ".join(words)


def title_similarity(a: str, b: str) -> float:
    matcher = SequenceMatcher(None, normalize_title(a), normalize_title(b))
    # The quick ratios are cheap upper bounds: skip the full comparison when they're low.
    if matcher.real_quick_ratio() < 0.6 or matcher.quick_ratio() < 0.6:
        return 0.0
    return matcher.ratio()


def score(tmdb: TmdbTitle, imdb: ImdbTitle) -> float | None:
    """Confidence in [0, 1] that two records are the same title, or None if they can't be."""
    if tmdb.type != imdb.type or tmdb.year is None or imdb.year is None:
        return None
    year_gap = abs(tmdb.year - imdb.year)
    if year_gap > YEAR_TOLERANCE:
        return None
    if tmdb.runtime_min and imdb.runtime_min:
        runtime_gap = abs(tmdb.runtime_min - imdb.runtime_min)
        if runtime_gap > RUNTIME_TOLERANCE_MIN:
            return None
        runtime_score = 1 - runtime_gap / (2 * RUNTIME_TOLERANCE_MIN)
    else:
        runtime_score = 0.5  # unknown runtime: neither evidence for nor against

    tmdb_names = {n for n in (tmdb.title_en, tmdb.original_title) if n}
    imdb_names = {n for n in (imdb.primary_title, imdb.original_title) if n}
    similarity = max((title_similarity(a, b) for a in tmdb_names for b in imdb_names), default=0)
    year_score = 1.0 if year_gap == 0 else 0.5
    return TITLE_WEIGHT * similarity + YEAR_WEIGHT * year_score + RUNTIME_WEIGHT * runtime_score


class FuzzyIndex:
    """IMDb titles bucketed by (type, year), so each lookup only scores plausible candidates."""

    def __init__(self, titles: Iterable[ImdbTitle]) -> None:
        self._buckets: dict[tuple[str, int], list[ImdbTitle]] = defaultdict(list)
        for t in titles:
            if t.year is not None:
                self._buckets[(t.type, t.year)].append(t)

    def best_match(self, tmdb: TmdbTitle) -> tuple[ImdbTitle | None, float]:
        if tmdb.year is None:
            return None, 0.0
        best: ImdbTitle | None = None
        best_score = 0.0
        for year in range(tmdb.year - YEAR_TOLERANCE, tmdb.year + YEAR_TOLERANCE + 1):
            for candidate in self._buckets.get((tmdb.type, year), []):
                s = score(tmdb, candidate)
                if s is not None and s > best_score:
                    best, best_score = candidate, s
        return best, best_score
