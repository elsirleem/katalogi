import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, cast

from google.cloud import bigquery

from katalogi.ai import overviews
from katalogi.ai.overviews import Candidate

NOW = datetime(2026, 12, 18, 1, 0, tzinfo=UTC)


class FakeStore:
    def __init__(self, candidates: list[Candidate], used: int = 0) -> None:
        self._candidates = candidates
        self.used = used
        self.appended: list[dict[str, Any]] = []
        self.limits: list[int] = []

    def candidates(self, limit: int) -> list[Candidate]:
        self.limits.append(limit)
        return self._candidates[:limit]

    def characters_this_month(self) -> int:
        return self.used

    def append(self, rows: list[dict[str, Any]]) -> None:
        self.appended += rows


class FakeTranslator:
    def __init__(self) -> None:
        self.requests: list[list[str]] = []

    def to_finnish(self, texts: Sequence[str]) -> list[str]:
        self.requests.append(list(texts))
        return [f"fi:{t}" for t in texts]


def candidate(n: int, chars: int = 100) -> Candidate:
    return Candidate(f"kt_{n:016x}", "x" * (chars - 1) + str(n % 10))


def test_translations_are_stored_with_their_source_hash_and_method() -> None:
    store, translator = FakeStore([candidate(1)]), FakeTranslator()

    result = overviews.run(store, translator, per_run=50, monthly_characters=400_000, now=NOW)

    [row] = store.appended
    text = candidate(1).overview_en
    assert row == {
        "katalogi_id": "kt_0000000000000001",
        "source_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "method": "cloud-translation-v3/nmt",
        "method_version": "1",
        "overview_fi": f"fi:{text}",
        "characters": 100,
        "created_at": "2026-12-18T01:00:00+00:00",
    }
    assert result == overviews.Result(1, 100, 100, stopped_by_budget=False)


def test_at_most_per_run_titles_are_asked_for() -> None:
    store = FakeStore([candidate(n) for n in range(80)])

    result = overviews.run(store, FakeTranslator(), per_run=50, monthly_characters=400_000)

    assert store.limits == [50]
    assert result.translated == 50


def test_the_month_stops_before_the_free_tier_runs_out() -> None:
    store = FakeStore([candidate(n, chars=1000) for n in range(10)], used=397_500)

    result = overviews.run(store, FakeTranslator(), per_run=50, monthly_characters=400_000)

    assert result.translated == 2  # 397,500 + 2 x 1,000 <= 400,000 < + 3 x 1,000
    assert result.month_characters == 399_500
    assert result.stopped_by_budget


def test_the_free_tier_caps_any_budget_set_higher() -> None:
    store = FakeStore([candidate(1, chars=1000)], used=499_500)
    assert (
        overviews.run(store, FakeTranslator(), per_run=50, monthly_characters=10**9).translated == 0
    )


def test_requests_stay_under_the_recommended_size() -> None:
    translator = FakeTranslator()
    store = FakeStore([candidate(n, chars=10_000) for n in range(5)])

    overviews.run(store, translator, per_run=50, monthly_characters=400_000)

    assert [len(r) for r in translator.requests] == [2, 2, 1]


def test_nothing_to_translate_writes_nothing() -> None:
    store, translator = FakeStore([]), FakeTranslator()
    assert overviews.run(store, translator, per_run=50, monthly_characters=400_000).translated == 0
    assert store.appended == []
    assert translator.requests == []


class FakeLoadJob:
    def result(self) -> None:
        return None


class FakeBigQuery:
    def __init__(self) -> None:
        self.loads: list[tuple[list[dict[str, Any]], str, Any]] = []

    def get_table(self, table: str) -> Any:
        return type("Table", (), {"schema": []})()

    def load_table_from_json(
        self, rows: list[dict[str, Any]], table: str, job_config: Any
    ) -> FakeLoadJob:
        self.loads.append((rows, table, job_config))
        return FakeLoadJob()


def test_appending_never_creates_the_table() -> None:
    # The job may write to ai.fi_overviews only: creating a table would need more access.
    client = FakeBigQuery()
    store = overviews.BigQueryOverviewStore(
        cast(bigquery.Client, client), "p.marts.golden_titles", "p.ai.fi_overviews"
    )

    store.append([{"katalogi_id": "kt_0000000000000001"}])

    [(_, table, config)] = client.loads
    assert table == "p.ai.fi_overviews"
    assert config.create_disposition == bigquery.CreateDisposition.CREATE_NEVER
    assert config.write_disposition == bigquery.WriteDisposition.WRITE_APPEND


def test_only_characters_past_the_free_tier_are_billed() -> None:
    assert overviews.billable(499_000) == 0
    assert overviews.billable(500_250) == 250
    assert overviews.usd(1_000_000) == 20.0
