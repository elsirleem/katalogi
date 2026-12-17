"""Merge a matched IMDb + TMDB (+ Wikidata) title into one golden record.

Field precedence follows the brief (CLAUDE.md section 6).
"""

import hashlib
from datetime import datetime

from katalogi.matching.resolve import Match
from katalogi.models import (
    ExternalIds,
    GoldenTitle,
    Lineage,
    MatchInfo,
    Overview,
    People,
    Rating,
    Ratings,
    SourceName,
    TitleNames,
)
from katalogi.sources.wikidata import WikidataIds


def katalogi_id(*, imdb_id: str | None = None, tmdb_ref: str | None = None) -> str:
    """Stable across runs: derived from the IMDb id when there is one, else the TMDB id."""
    if imdb_id:
        key = f"imdb:{imdb_id}"
    elif tmdb_ref:
        key = f"tmdb:{tmdb_ref}"
    else:
        raise ValueError("Need an IMDb id or a TMDB reference")
    return "kt_" + hashlib.sha256(key.encode()).hexdigest()[:16]


def build_golden(match: Match, wikidata: WikidataIds | None, updated_at: datetime) -> GoldenTitle:
    imdb, tmdb = match.imdb, match.tmdb
    sources: list[SourceName] = ["imdb", "tmdb"]
    if wikidata:
        sources.append("wikidata")

    return GoldenTitle(
        katalogi_id=katalogi_id(imdb_id=imdb.imdb_id),
        type=imdb.type,
        ids=ExternalIds(
            imdb=imdb.imdb_id,
            tmdb=tmdb.tmdb_id,
            wikidata=wikidata.qid if wikidata else None,
        ),
        title=TitleNames(
            original=imdb.original_title or tmdb.original_title or imdb.primary_title,
            en=tmdb.title_en or imdb.primary_title,
            fi=tmdb.title_fi or imdb.title_fi,  # TMDB fi-FI, then IMDb's Finnish aka
        ),
        year=imdb.year if imdb.year is not None else tmdb.year,
        runtime_min=imdb.runtime_min if imdb.runtime_min is not None else tmdb.runtime_min,
        genres=list(imdb.genres or tmdb.genres),
        countries=list(
            wikidata.countries if wikidata and wikidata.countries else tmdb.origin_countries
        ),
        overview=Overview(en=tmdb.overview_en, fi=tmdb.overview_fi, fi_ai_generated=False),
        people=People(directors=list(tmdb.directors), top_cast=list(tmdb.top_cast)),
        ratings=Ratings(
            imdb=Rating(score=imdb.rating, votes=imdb.votes)
            if imdb.rating is not None and imdb.votes
            else None,
            tmdb=Rating(score=tmdb.rating, votes=tmdb.votes)
            if tmdb.rating is not None and tmdb.votes
            else None,
        ),
        availability_fi=list(tmdb.availability_fi),
        match=MatchInfo(method=match.method, confidence=match.confidence),
        lineage=Lineage(sources=sources, updated_at=updated_at, ai_generator=None),  # no AI locally
    )
