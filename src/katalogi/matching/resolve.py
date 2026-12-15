"""Entity resolution: link each TMDB title to one IMDb title. Rules: docs/adr/0002."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from katalogi.matching.fuzzy import FuzzyIndex
from katalogi.matching.records import ImdbTitle, TmdbTitle
from katalogi.models import MatchMethod
from katalogi.sources.wikidata import WikidataIds


@dataclass(frozen=True)
class Match:
    imdb: ImdbTitle
    tmdb: TmdbTitle
    method: MatchMethod
    confidence: float


@dataclass(frozen=True)
class Reject:
    source: Literal["imdb", "tmdb"]
    source_id: str
    title: str | None
    year: int | None
    reason: str
    best_candidate: str | None = None
    best_score: float | None = None


def resolve(
    imdb_titles: Sequence[ImdbTitle],
    tmdb_titles: Sequence[TmdbTitle],
    wikidata: Sequence[WikidataIds],
    *,
    min_confidence: float,
) -> tuple[list[Match], list[Reject]]:
    imdb_by_id = {t.imdb_id: t for t in imdb_titles}
    imdb_via_wikidata: dict[tuple[str, int], str] = {}
    for w in sorted(wikidata, key=lambda w: w.qid):
        if w.tmdb_movie_id:
            imdb_via_wikidata.setdefault(("movie", w.tmdb_movie_id), w.imdb_id)
        if w.tmdb_tv_id:
            imdb_via_wikidata.setdefault(("tv", w.tmdb_tv_id), w.imdb_id)

    matches: dict[str, Match] = {}  # by IMDb id: each IMDb title is linked at most once
    rejects: list[Reject] = []
    no_id_link: list[TmdbTitle] = []

    # 1. Shared ids: TMDB's own IMDb cross-reference first, then Wikidata's.
    for tmdb in sorted(tmdb_titles, key=lambda t: (t.media, t.tmdb_id)):
        link = _id_link(tmdb, imdb_by_id, imdb_via_wikidata)
        if link is None:
            no_id_link.append(tmdb)
            continue
        imdb_id, method = link
        imdb = imdb_by_id[imdb_id]
        if imdb.type != tmdb.type:
            rejects.append(_reject_tmdb(tmdb, "type_mismatch", imdb_id))
        elif imdb_id in matches:
            rejects.append(_reject_tmdb(tmdb, "duplicate_link", imdb_id))
        else:
            matches[imdb_id] = Match(imdb, tmdb, method, 1.0)

    # 2. Fuzzy fallback, only against IMDb titles nothing has claimed yet.
    index = FuzzyIndex(t for t in imdb_titles if t.imdb_id not in matches)
    for tmdb in no_id_link:
        best, best_score = index.best_match(tmdb)
        if best is None:
            rejects.append(_reject_tmdb(tmdb, "no_candidate"))
        elif best_score < min_confidence:
            rejects.append(_reject_tmdb(tmdb, "low_confidence", best.imdb_id, best_score))
        elif best.imdb_id in matches:
            rejects.append(_reject_tmdb(tmdb, "duplicate_link", best.imdb_id, best_score))
        else:
            matches[best.imdb_id] = Match(best, tmdb, "fuzzy", round(best_score, 3))

    # 3. IMDb titles no TMDB record links to.
    rejects += [
        Reject("imdb", t.imdb_id, t.primary_title, t.year, "no_tmdb_match")
        for t in imdb_titles
        if t.imdb_id not in matches
    ]
    return list(matches.values()), rejects


def _id_link(
    tmdb: TmdbTitle,
    imdb_by_id: dict[str, ImdbTitle],
    imdb_via_wikidata: dict[tuple[str, int], str],
) -> tuple[str, MatchMethod] | None:
    if tmdb.imdb_id and tmdb.imdb_id in imdb_by_id:
        return tmdb.imdb_id, "tmdb_external_id"
    via = imdb_via_wikidata.get((tmdb.media, tmdb.tmdb_id))
    if via and via in imdb_by_id:
        return via, "wikidata_id"
    return None


def _reject_tmdb(
    tmdb: TmdbTitle, reason: str, candidate: str | None = None, score: float | None = None
) -> Reject:
    return Reject(
        source="tmdb",
        source_id=tmdb.ref,
        title=tmdb.title_en or tmdb.original_title,
        year=tmdb.year,
        reason=reason,
        best_candidate=candidate,
        best_score=round(score, 3) if score is not None else None,
    )
