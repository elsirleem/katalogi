from typing import Any, cast

import pytest
from google.cloud import bigquery

from katalogi.serving import publish
from katalogi.serving.mongo import MongoTitleRepository, Neighbour
from tests.unit.api.test_api import SHAWSHANK


class FakeRow(dict[str, Any]):
    pass


class FakeTable:
    def __init__(self, num_rows: int) -> None:
        self.num_rows = num_rows


SIMILAR_TABLE = "p.marts.title_similar"


class FakeBigQuery:
    def __init__(
        self, rows: list[dict[str, Any]], similar: list[dict[str, Any]] | None = None
    ) -> None:
        self.rows = rows
        self.similar = similar or []

    def get_table(self, table: str) -> FakeTable:
        return FakeTable(len(self.rows))

    def list_rows(self, table: str, page_size: int) -> list[FakeRow]:
        return [FakeRow(r) for r in (self.similar if table == SIMILAR_TABLE else self.rows)]


class FakeRepository:
    def __init__(self) -> None:
        self.written: list[Any] = []
        self.indexed = False

    def ensure_indexes(self) -> None:
        self.indexed = True

    def upsert_many(self, titles: Any) -> int:
        self.written.extend(titles)
        return len(self.written)

    def set_similar(self, neighbours: Any) -> int:
        self.neighbours = dict(neighbours)
        return len(self.neighbours)

    def count(self) -> int:
        return len(self.written)


def run(
    rows: list[dict[str, Any]],
    repository: FakeRepository,
    similar: list[dict[str, Any]] | None = None,
) -> int:
    client = cast(bigquery.Client, FakeBigQuery(rows, similar))
    return publish.run(
        client, "p.marts.golden_titles", cast(MongoTitleRepository, repository), SIMILAR_TABLE
    )


def test_neighbours_are_stored_after_the_records() -> None:
    repository = FakeRepository()
    similar = [
        {
            "katalogi_id": SHAWSHANK.katalogi_id,
            "similar": [{"katalogi_id": "kt_0000000000000001", "score": 0.9}],
        }
    ]

    run([SHAWSHANK.model_dump()], repository, similar)

    assert repository.neighbours == {SHAWSHANK.katalogi_id: [Neighbour("kt_0000000000000001", 0.9)]}


def test_publishes_every_mart_row_as_a_golden_record() -> None:
    repository = FakeRepository()

    assert run([SHAWSHANK.model_dump()], repository) == 1
    assert repository.indexed
    assert repository.written == [SHAWSHANK]


def test_an_empty_mart_is_refused() -> None:
    repository = FakeRepository()
    with pytest.raises(RuntimeError, match="empty"):
        run([], repository)
    assert repository.written == []
