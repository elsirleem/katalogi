"""title-changed events: one per TMDB title an ingest run fetched.

The event carries the parsed TMDB fields, so a subscriber (serving-sync) can update the
serving store without calling TMDB or BigQuery. A BigQuery subscription keeps every event
in raw.title_change_events.
"""

from collections.abc import Mapping
from concurrent.futures import Future
from datetime import date, datetime
from typing import Any, Literal, Protocol, Self

from pydantic import BaseModel, ConfigDict

from katalogi.matching.records import parse_tmdb
from katalogi.models import Availability, CastMember, Person
from katalogi.sources.tmdb import MediaType


class TmdbSnapshot(BaseModel):
    """The TMDB side of a title, as parsed for matching and merging."""

    model_config = ConfigDict(frozen=True, from_attributes=True)

    original_title: str | None = None
    title_en: str | None = None
    title_fi: str | None = None
    overview_en: str | None = None
    overview_fi: str | None = None
    year: int | None = None
    runtime_min: int | None = None
    genres: list[str] = []
    origin_countries: list[str] = []
    directors: list[Person] = []
    top_cast: list[CastMember] = []
    rating: float | None = None
    votes: int | None = None
    availability_fi: list[Availability] = []


class TitleChanged(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: Literal[1] = 1
    media: MediaType
    tmdb_id: int
    imdb_id: str | None  # the IMDb id the title was fetched for
    ingest_date: date
    fetched_at: datetime
    tmdb: TmdbSnapshot

    @classmethod
    def from_payload(
        cls,
        media: MediaType,
        payload: Mapping[str, Any],
        *,
        imdb_id: str | None,
        ingest_date: date,
        fetched_at: datetime,
    ) -> Self:
        parsed = parse_tmdb(media, payload)
        return cls(
            media=media,
            tmdb_id=parsed.tmdb_id,
            imdb_id=imdb_id,
            ingest_date=ingest_date,
            fetched_at=fetched_at,
            tmdb=TmdbSnapshot.model_validate(parsed),
        )


class EventPublisher(Protocol):
    def publish(self, event: TitleChanged) -> None: ...

    def flush(self) -> int:
        """Wait until every published event is accepted. Returns how many; raises on failure."""


class NullPublisher:
    """For the local stack, which has no Pub/Sub."""

    def publish(self, event: TitleChanged) -> None:
        pass

    def flush(self) -> int:
        return 0


class _Publisher(Protocol):  # the slice of pubsub_v1.PublisherClient used here
    def publish(self, topic: str, data: bytes, **attrs: str) -> "Future[str]": ...


class PubSubPublisher:
    def __init__(self, client: _Publisher, topic_path: str) -> None:
        self._client = client
        self._topic = topic_path
        self._pending: list[Future[str]] = []

    @classmethod
    def create(cls, project_id: str, topic: str) -> Self:
        import google.cloud.pubsub_v1 as pubsub_v1  # cloud only; untyped

        client = pubsub_v1.PublisherClient()
        return cls(client, client.topic_path(project_id, topic))

    def publish(self, event: TitleChanged) -> None:
        # Attributes let subscribers filter without parsing the body.
        future = self._client.publish(
            self._topic,
            event.model_dump_json().encode(),
            media=event.media,
            tmdb_id=str(event.tmdb_id),
        )
        self._pending.append(future)

    def flush(self) -> int:
        done = 0
        for future in self._pending:
            future.result(timeout=60)
            done += 1
        self._pending.clear()
        return done
