"""MongoDB serving store: golden records keyed by katalogi_id."""

from collections.abc import Iterable, Iterator
from datetime import datetime
from itertools import batched
from typing import Any, Literal, Protocol, Self

from pymongo import ASCENDING, MongoClient, ReplaceOne
from pymongo.collection import Collection

from katalogi.config import Settings
from katalogi.models import GoldenTitle, TitleType

ExternalSource = Literal["imdb", "wikidata", "tmdb_movie", "tmdb_tv"]
Document = dict[str, Any]


class TitleRepository(Protocol):
    def get(self, katalogi_id: str) -> GoldenTitle | None: ...

    def get_by_external(self, source: ExternalSource, external_id: str) -> GoldenTitle | None: ...

    def ping(self) -> None:
        """Raise if the store is unreachable."""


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
        self._titles.create_index(
            [("ids.imdb", ASCENDING)],
            unique=True,
            partialFilterExpression={"ids.imdb": {"$type": "string"}},
        )
        self._titles.create_index(
            [("type", ASCENDING), ("ids.tmdb", ASCENDING)],
            unique=True,
            partialFilterExpression={"ids.tmdb": {"$type": "int"}},
        )
        self._titles.create_index([("ids.wikidata", ASCENDING)])

    def upsert_many(self, titles: Iterable[GoldenTitle], batch_size: int = 1000) -> int:
        """Insert or replace by katalogi_id, so re-publishing the same build changes nothing."""
        written = 0
        for batch in batched(titles, batch_size):
            ops = [ReplaceOne({"_id": t.katalogi_id}, _to_document(t), upsert=True) for t in batch]
            self._titles.bulk_write(ops, ordered=False)
            written += len(ops)
        return written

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


def _to_document(title: GoldenTitle) -> Document:
    return {"_id": title.katalogi_id, **title.model_dump()}


def _from_document(doc: Document | None) -> GoldenTitle | None:
    return GoldenTitle.model_validate(doc) if doc else None
