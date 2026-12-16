"""serving-sync: apply title-changed events to the serving store between daily publishes.

An event carries TMDB's latest view of one title. Only the fields TMDB owns under the field
precedence (CLAUDE.md section 6) change here: overviews, people, the TMDB rating, Finnish
availability, and the English and Finnish titles when TMDB has them. Fields IMDb or Wikidata
own wait for the next daily publish, as do titles not in the store yet (a new title needs
matching first).

Pub/Sub delivers at least once and in no fixed order, so an update applies only if it is
newer than the record's lineage.updated_at. Publishing sets that to the dbt build time, which
is after every fetch the build used, so replays of those events are skipped too.
"""

from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from katalogi.events import TitleChanged, TmdbSnapshot
from katalogi.matching.records import MEDIA_TO_TYPE
from katalogi.models import Rating, TitleType

Outcome = Literal["applied", "skipped"]


class SyncStore(Protocol):
    def apply_tmdb_update(
        self, title_type: TitleType, tmdb_id: int, fetched_at: datetime, fields: dict[str, Any]
    ) -> bool: ...


def tmdb_fields(tmdb: TmdbSnapshot) -> dict[str, Any]:
    """The TMDB-owned fields of a golden record, as dotted paths for a MongoDB $set."""
    rating = (
        Rating(score=tmdb.rating, votes=tmdb.votes).model_dump()
        if tmdb.rating is not None and tmdb.votes
        else None
    )
    fields: dict[str, Any] = {
        "overview.en": tmdb.overview_en,
        "people.directors": [p.model_dump() for p in tmdb.directors],
        "people.top_cast": [c.model_dump() for c in tmdb.top_cast],
        "ratings.tmdb": rating,
        "availability_fi": [a.model_dump() for a in tmdb.availability_fi],
    }
    # TMDB wins for these when it has a value; otherwise the record keeps its fallback.
    if tmdb.title_en:
        fields["title.en"] = tmdb.title_en
    if tmdb.title_fi:
        fields["title.fi"] = tmdb.title_fi
    if tmdb.overview_fi:
        fields["overview.fi"] = tmdb.overview_fi
        fields["overview.fi_ai_generated"] = False
    return fields


def handle(event: TitleChanged, store: SyncStore) -> Outcome:
    fetched_at = event.fetched_at  # ingest writes naive UTC
    if fetched_at.tzinfo is None:
        fetched_at = fetched_at.replace(tzinfo=UTC)
    applied = store.apply_tmdb_update(
        MEDIA_TO_TYPE[event.media], event.tmdb_id, fetched_at, tmdb_fields(event.tmdb)
    )
    return "applied" if applied else "skipped"
