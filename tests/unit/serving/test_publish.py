from typing import Any, cast

import pytest
from google.cloud import bigquery

from katalogi.serving import publish
from katalogi.serving.mongo import MongoTitleRepository, Neighbour, Replaced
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
    def __init__(self, removed: list[str] | None = None) -> None:
        self.written: list[Any] = []
        self.indexed = False
        self.removed = removed or []

    def ensure_indexes(self) -> None:
        self.indexed = True

    def replace_catalogue(self, titles: Any, similar: Any, max_removed_fraction: float) -> Replaced:
        self.written.extend(titles)
        self.neighbours = similar
        self.max_removed_fraction = max_removed_fraction
        return Replaced(len(self.written), self.removed)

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


def test_neighbours_are_written_with_the_records() -> None:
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


def test_publish_passes_its_removal_limit_and_reports_what_left() -> None:
    repository = FakeRepository(removed=["kt_00000000000000aa"])
    client = cast(bigquery.Client, FakeBigQuery([SHAWSHANK.model_dump()]))

    publish.run(client, "p.marts.golden_titles", cast(MongoTitleRepository, repository), None, 0.2)

    assert repository.max_removed_fraction == 0.2
    assert repository.neighbours is None  # no similar table: records are written without
