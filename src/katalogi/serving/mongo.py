"""MongoDB serving store: golden records keyed by katalogi_id."""

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import batched
from typing import Any, Literal, NamedTuple, Protocol, Self

from pymongo import ASCENDING, DESCENDING, TEXT, IndexModel, MongoClient, ReplaceOne
from pymongo.collection import Collection

from katalogi.config import Settings
from katalogi.models import (
    AvailabilityType,
    GoldenTitle,
    ProviderCount,
    TitleSummary,
    TitleType,
)

ExternalSource = Literal["imdb", "wikidata", "tmdb_movie", "tmdb_tv"]
Document = dict[str, Any]

VOTES = "ratings.imdb.votes"
# Lists are ordered most-voted first; katalogi_id breaks ties, so the order is total and a
# page boundary is one exact position (keyset pagination: no skipped or repeated titles).
LIST_ORDER = [(VOTES, DESCENDING), ("_id", ASCENDING)]
SUMMARY_PROJECTION: Document = {"_id": 0} | dict.fromkeys(TitleSummary.model_fields, 1)


INDEXES = [
    # Lookups, and one record per IMDb id and per TMDB id.
    IndexModel(
        [("ids.imdb", ASCENDING)],
        unique=True,
        partialFilterExpression={"ids.imdb": {"$type": "string"}},
    ),
    IndexModel(
        [("type", ASCENDING), ("ids.tmdb", ASCENDING)],
        unique=True,
        partialFilterExpression={"ids.tmdb": {"$type": "int"}},
    ),
    IndexModel([("ids.wikidata", ASCENDING)]),
    # For GET /titles and /availability: the list order, `q`, and the provider filter.
    IndexModel(LIST_ORDER, name="list_order"),
    IndexModel(
        [("title.original", TEXT), ("title.en", TEXT), ("title.fi", TEXT)],
        name="title_text",
        default_language="none",  # titles mix languages: no stemming or stop words
    ),
    IndexModel([("availability_fi.provider", ASCENDING)]),
]


@dataclass(frozen=True)
class TitleFilter:
    """What a list must match: every filter given, all at once."""

    q: str | None = None  # every word must appear in one of the titles
    type: TitleType | None = None
    year_from: int | None = None
    year_to: int | None = None
    genre: str | None = None
    provider: str | None = None
    availability: AvailabilityType | None = None
    available: bool = False  # on at least one Finnish provider


class Neighbour(NamedTuple):
    katalogi_id: str
    score: float


class Replaced(NamedTuple):
    written: int
    removed: list[str]  # katalogi_ids no longer in the build


@dataclass(frozen=True)
class Position:
    """The last title of a page, in list order. The next page starts right after it."""

    imdb_votes: int | None
    katalogi_id: str

    @classmethod
    def of(cls, title: TitleSummary) -> Self:
        votes = title.ratings.imdb.votes if title.ratings.imdb else None
        return cls(votes, title.katalogi_id)


class TitleRepository(Protocol):
    def get(self, katalogi_id: str) -> GoldenTitle | None: ...

    def get_by_external(self, source: ExternalSource, external_id: str) -> GoldenTitle | None: ...

    def list_titles(
        self, title_filter: TitleFilter, after: Position | None, limit: int
    ) -> list[TitleSummary]:
        """Up to `limit` matching titles, in list order, starting after `after`."""
        ...

    def providers(self) -> list[ProviderCount]:
        """Every Finnish provider with how many titles it has, most first."""
        ...

    def similar(self, katalogi_id: str) -> list[Neighbour] | None:
        """The title's nearest neighbours, nearest first; None if there's no such title."""
        ...

    def summaries(self, katalogi_ids: Sequence[str]) -> list[TitleSummary]:
        """Summaries of these titles, in the order given; unknown ids are left out."""
        ...

    def ping(self) -> None:
        """Raise if the store is unreachable."""


def search_phrase(q: str) -> str:
    """$text matches any bare word, but every quoted phrase: quote each word to require all."""
    words = (word.replace('"', "") for word in q.split())
    return " ".join(f'"{word}"' for word in words if word)


def after_clause(position: Position) -> Document:
    """Titles that come after `position` in list order (missing votes sort last)."""
    if position.imdb_votes is None:
        return {VOTES: None, "_id": {"$gt": position.katalogi_id}}
    return {
        "$or": [
            {VOTES: {"$lt": position.imdb_votes}},
            {VOTES: position.imdb_votes, "_id": {"$gt": position.katalogi_id}},
            {VOTES: None},
        ]
    }


def list_query(title_filter: TitleFilter, after: Position | None) -> Document:
    f = title_filter
    clauses: list[Document] = []
    if f.q and (phrase := search_phrase(f.q)):
        clauses.append({"$text": {"$search": phrase}})
    if f.type:
        clauses.append({"type": f.type})
    year = {op: v for op, v in (("$gte", f.year_from), ("$lte", f.year_to)) if v is not None}
    if year:
        clauses.append({"year": year})
    if f.genre:
        clauses.append({"genres": f.genre})
    offer = {k: v for k, v in (("provider", f.provider), ("type", f.availability)) if v}
    if offer:
        clauses.append({"availability_fi": {"$elemMatch": offer}})
    elif f.available:
        clauses.append({"availability_fi.0": {"$exists": True}})
    if after is not None:
        clauses.append(after_clause(after))
    if len(clauses) > 1:
        return {"$and": clauses}
    return clauses[0] if clauses else {}


def external_filter(source: ExternalSource, external_id: str) -> Document:
    match source:
        case "imdb":
            return {"ids.imdb": external_id}
        case "wikidata":
            return {"ids.wikidata": external_id}
        case "tmdb_movie":
            return {"type": "movie", "ids.tmdb": int(external_id)}
        case "tmdb_tv":
            return {"type": "series", "ids.tmdb": int(external_id)}


class MongoTitleRepository:
    def __init__(self, client: MongoClient[Document], database: str) -> None:
        self._client = client
        self._titles: Collection[Document] = client[database]["titles"]

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        client: MongoClient[Document] = MongoClient(
            settings.mongo_connection_uri(),
            tz_aware=True,
            serverSelectionTimeoutMS=5000,
            appname="katalogi",
        )
        return cls(client, settings.mongo_database)

    def ensure_indexes(self) -> None:
        """Create any missing index, in one round trip: a no-op when they all exist."""
        self._titles.create_indexes(INDEXES)

    def upsert_many(
        self,
        titles: Iterable[GoldenTitle],
        similar: Mapping[str, Sequence[Neighbour]] | None = None,
        batch_size: int = 1000,
    ) -> int:
        """Insert or replace by katalogi_id, so re-publishing the same build changes nothing.
        With `similar`, each record is written with its neighbours, in the same write."""
        written = 0
        for batch in batched(titles, batch_size):
            ops = [
                ReplaceOne({"_id": t.katalogi_id}, _to_document(t, similar), upsert=True)
                for t in batch
            ]
            self._titles.bulk_write(ops, ordered=False)
            written += len(ops)
        return written

    def replace_catalogue(
        self,
        titles: Iterable[GoldenTitle],
        similar: Mapping[str, Sequence[Neighbour]] | None = None,
        max_removed_fraction: float = 0.1,
    ) -> Replaced:
        """Make the served titles exactly this build: upsert every title, then delete those
        the build no longer has (they left the scope or stopped matching).

        Re-running it fixes a run that died halfway. Refuses to delete more than
        `max_removed_fraction` of the served titles: that's more likely a broken build than
        real churn, so it raises (failing the job) instead, after the upserts.
        """
        published: set[str] = set()

        def tracked() -> Iterator[GoldenTitle]:
            for title in titles:
                published.add(title.katalogi_id)
                yield title

        written = self.upsert_many(tracked(), similar)
        stale = sorted(
            doc["_id"] for doc in self._titles.find({"_id": {"$nin": list(published)}}, {"_id": 1})
        )
        served = written + len(stale)
        if stale and len(stale) > max_removed_fraction * served:
            raise RuntimeError(
                f"The build would remove {len(stale)} of {served} served titles, over "
                f"{max_removed_fraction:.0%}: refusing. They stay served; check the build, then "
                "raise PUBLISH_MAX_REMOVED_FRACTION for one run if it's right."
            )
        if stale:
            self._titles.delete_many({"_id": {"$in": stale}})
        return Replaced(written, stale)

    def apply_tmdb_update(
        self, title_type: TitleType, tmdb_id: int, fetched_at: datetime, fields: Document
    ) -> bool:
        """Set fields on the record for a TMDB title, unless the record is newer than the update.

        One atomic conditional update, so a late or repeated event can't overwrite newer data.
        Returns whether a record was updated.
        """
        result = self._titles.update_one(
            {"type": title_type, "ids.tmdb": tmdb_id, "lineage.updated_at": {"$lt": fetched_at}},
            {"$set": {**fields, "lineage.updated_at": fetched_at}},
        )
        return result.matched_count == 1

    def get(self, katalogi_id: str) -> GoldenTitle | None:
        return _from_document(self._titles.find_one({"_id": katalogi_id}))

    def get_by_external(self, source: ExternalSource, external_id: str) -> GoldenTitle | None:
        return _from_document(self._titles.find_one(external_filter(source, external_id)))

    def list_titles(
        self, title_filter: TitleFilter, after: Position | None, limit: int
    ) -> list[TitleSummary]:
        found = self._titles.find(list_query(title_filter, after), SUMMARY_PROJECTION)
        return [TitleSummary.model_validate(doc) for doc in found.sort(LIST_ORDER).limit(limit)]

    def providers(self) -> list[ProviderCount]:
        pipeline: list[Document] = [
            {"$unwind": "$availability_fi"},
            # A title can be on one provider several ways (rent and buy): count it once.
            {"$group": {"_id": {"provider": "$availability_fi.provider", "title": "$_id"}}},
            {"$group": {"_id": "$_id.provider", "titles": {"$sum": 1}}},
            {"$sort": {"titles": DESCENDING, "_id": ASCENDING}},
        ]
        return [
            ProviderCount(provider=doc["_id"], titles=doc["titles"])
            for doc in self._titles.aggregate(pipeline)
        ]

    def similar(self, katalogi_id: str) -> list[Neighbour] | None:
        doc = self._titles.find_one({"_id": katalogi_id}, {"similar": 1})
        if doc is None:
            return None
        return [Neighbour(n["katalogi_id"], n["score"]) for n in doc.get("similar", [])]

    def summaries(self, katalogi_ids: Sequence[str]) -> list[TitleSummary]:
        found = self._titles.find({"_id": {"$in": list(katalogi_ids)}}, SUMMARY_PROJECTION)
        by_id = {doc["katalogi_id"]: TitleSummary.model_validate(doc) for doc in found}
        return [by_id[i] for i in katalogi_ids if i in by_id]

    def iter_all(self) -> Iterator[GoldenTitle]:
        for doc in self._titles.find({}).sort("_id", ASCENDING):
            title = _from_document(doc)
            if title is not None:
                yield title

    def count(self) -> int:
        return self._titles.count_documents({})

    def ping(self) -> None:
        self._client.admin.command("ping")

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def _to_document(
    title: GoldenTitle, similar: Mapping[str, Sequence[Neighbour]] | None = None
) -> Document:
    doc: Document = {"_id": title.katalogi_id, **title.model_dump()}
    if similar is not None:
        doc["similar"] = [n._asdict() for n in similar.get(title.katalogi_id, [])]
    return doc


def _from_document(doc: Document | None) -> GoldenTitle | None:
    return GoldenTitle.model_validate(doc) if doc else None
