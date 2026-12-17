from typing import Any

import pytest
from google.api_core import exceptions
from pydantic import SecretStr

from katalogi.api.search import BigQuerySemanticSearch, Cache, SearchUnavailable, normalize
from katalogi.config import Settings
from katalogi.serving.mongo import Neighbour


class FakeJob:
    total_bytes_billed = 20 * 2**20

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def result(self, timeout: float) -> list[dict[str, Any]]:
        return self.rows


class FakeBigQuery:
    def __init__(self, rows: list[dict[str, Any]] | None = None, error: Exception | None = None):
        self.rows = rows or []
        self.error = error
        self.calls: list[tuple[str, Any]] = []

    def query(self, sql: str, job_config: Any) -> FakeJob:
        self.calls.append((sql, job_config))
        if self.error:
            raise self.error
        return FakeJob(self.rows)


def search(client: FakeBigQuery, project: str = "p") -> BigQuerySemanticSearch:
    settings = Settings(_env_file=None, api_key=SecretStr("k"), gcp_project_id=project)  # type: ignore[call-arg]
    s = BigQuerySemanticSearch(settings)
    s._client = client
    return s


def test_search_embeds_the_query_and_caps_the_bill() -> None:
    client = FakeBigQuery([{"katalogi_id": "kt_0000000000000001", "score": 0.81234}])

    hits = search(client).nearest("dark nordic crime", 5)

    assert hits == [Neighbour("kt_0000000000000001", 0.8123)]
    [(sql, config)] = client.calls
    assert "`p.marts.title_embeddings`" in sql and "`p.ai.embedding_model`" in sql
    assert "768 as output_dimensionality, 'RETRIEVAL_QUERY'" in sql
    assert config.maximum_bytes_billed == 100 * 2**20
    params = {p.name: p.value for p in config.query_parameters}
    assert params == {"query": "dark nordic crime", "limit": 5}


def test_the_same_search_is_answered_from_the_cache() -> None:
    client = FakeBigQuery([{"katalogi_id": "kt_0000000000000001", "score": 0.8}])
    s = search(client)

    s.nearest("Dark  Nordic crime", 5)
    s.nearest("dark nordic CRIME", 5)

    assert len(client.calls) == 1


def api_error(kind: type[exceptions.GoogleAPICallError], reason: str = "") -> Exception:
    """A Google API error as the client raises it."""
    return kind(reason or "error", errors=[{"reason": reason}])


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (api_error(exceptions.Forbidden, "quotaExceeded"), "usage limit"),
        (api_error(exceptions.BadRequest, "bytesBilledLimitExceeded"), "usage limit"),
        (api_error(exceptions.InternalServerError), "Search failed"),
    ],
)
def test_backend_errors_become_unavailable(error: Exception, message: str) -> None:
    with pytest.raises(SearchUnavailable, match=message):
        search(FakeBigQuery(error=error)).nearest("crime", 5)


def test_a_query_that_could_not_be_embedded_is_unavailable() -> None:
    with pytest.raises(SearchUnavailable):
        search(FakeBigQuery([])).nearest("crime", 5)


def test_without_gcp_search_is_unavailable() -> None:
    with pytest.raises(SearchUnavailable, match="isn't configured"):
        search(FakeBigQuery(), project="").nearest("crime", 5)


def test_normalize_ignores_case_and_spacing() -> None:
    assert normalize("  Dark\tNordic  Crime ") == "dark nordic crime"


def test_cache_expires_and_evicts_the_least_recently_used() -> None:
    now = [0.0]
    cache = Cache(size=2, ttl=10, clock=lambda: now[0])
    a, b, c = ([Neighbour(f"kt_000000000000000{i}", 1.0)] for i in range(3))
    cache.put("a", a)
    cache.put("b", b)
    assert cache.get("a") == a  # "a" is now the most recent
    cache.put("c", c)  # evicts "b"
    assert cache.get("b") is None
    now[0] = 10
    assert cache.get("a") is None  # expired
