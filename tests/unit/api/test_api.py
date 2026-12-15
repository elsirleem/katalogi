from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from katalogi.api.app import create_app
from katalogi.config import Settings
from katalogi.matching.golden import build_golden
from katalogi.matching.records import ImdbTitle, parse_tmdb
from katalogi.matching.resolve import Match
from katalogi.models import GoldenTitle
from katalogi.serving.mongo import ExternalSource
from tests.conftest import load_fixture

API_KEY = "test-key"
SHAWSHANK = build_golden(
    Match(
        ImdbTitle("tt0111161", "movie", "The Shawshank Redemption", year=1994, runtime_min=142),
        parse_tmdb("movie", load_fixture("tmdb/movie_278.json")),
        "tmdb_external_id",
        1.0,
    ),
    None,
    datetime(2026, 12, 15, tzinfo=UTC),
)


class FakeRepository:
    def __init__(self, titles: list[GoldenTitle], healthy: bool = True) -> None:
        self.titles = {t.katalogi_id: t for t in titles}
        self.healthy = healthy

    def get(self, katalogi_id: str) -> GoldenTitle | None:
        return self.titles.get(katalogi_id)

    def get_by_external(self, source: ExternalSource, external_id: str) -> GoldenTitle | None:
        for t in self.titles.values():
            if (source == "imdb" and t.ids.imdb == external_id) or (
                source == "tmdb_movie" and t.type == "movie" and str(t.ids.tmdb) == external_id
            ):
                return t
        return None

    def ping(self) -> None:
        if not self.healthy:
            raise ConnectionError("mongo down")


def make_client(repository: FakeRepository) -> TestClient:
    settings = Settings(_env_file=None, api_key=SecretStr(API_KEY), log_format="console")  # type: ignore[call-arg]
    return TestClient(create_app(settings, repository))


@pytest.fixture
def client() -> Iterator[TestClient]:
    with make_client(FakeRepository([SHAWSHANK])) as c:
        c.headers["X-API-Key"] = API_KEY
        yield c


def test_get_title_returns_the_golden_record(client: TestClient) -> None:
    response = client.get(f"/titles/{SHAWSHANK.katalogi_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["title"]["fi"] == "Rita Hayworth - avain pakoon"
    assert body["ids"] == {"imdb": "tt0111161", "tmdb": 278, "wikidata": None}


@pytest.mark.parametrize(
    "path", ["/titles/by-external/imdb/tt0111161", "/titles/by-external/tmdb_movie/278"]
)
def test_lookup_by_external_id(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 200
    assert response.json()["katalogi_id"] == SHAWSHANK.katalogi_id


def test_unknown_title_uses_the_error_format(client: TestClient) -> None:
    response = client.get("/titles/kt_0000000000000000", headers={"X-Request-ID": "abc-123"})

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "not_found",
            "message": "No title with id kt_0000000000000000",
            "request_id": "abc-123",
        }
    }
    assert response.headers["X-Request-ID"] == "abc-123"


@pytest.mark.parametrize(
    "path",
    [
        "/titles/not-a-katalogi-id",
        "/titles/by-external/imdb/12345",
        "/titles/by-external/tmdb_movie/abc",
        "/titles/by-external/netflix/1",
    ],
)
def test_malformed_ids_are_rejected(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


@pytest.mark.parametrize("key", [None, "wrong-key"])
def test_titles_need_a_valid_api_key(key: str | None) -> None:
    with make_client(FakeRepository([SHAWSHANK])) as c:
        headers = {"X-API-Key": key} if key else {}
        response = c.get(f"/titles/{SHAWSHANK.katalogi_id}", headers=headers)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


def test_unsafe_request_id_is_replaced(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-ID": "bad id\nwith newline"})
    assert response.headers["X-Request-ID"] != "bad id\nwith newline"
    assert len(response.headers["X-Request-ID"]) == 32


def test_health_needs_no_key_and_reports_dependency_status() -> None:
    with make_client(FakeRepository([])) as c:
        assert c.get("/health").json() == {"status": "ok", "checks": {"mongodb": "ok"}}
    with make_client(FakeRepository([], healthy=False)) as c:
        response = c.get("/health")
    assert response.status_code == 503
    assert response.json()["checks"] == {"mongodb": "unreachable"}


def test_api_refuses_to_start_without_a_key() -> None:
    settings = Settings(_env_file=None, api_key=SecretStr(""))  # type: ignore[call-arg]
    with pytest.raises(RuntimeError, match="API_KEY"):
        create_app(settings, FakeRepository([]))


def test_openapi_schema_is_generated(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    assert {
        "/health",
        "/titles/{katalogi_id}",
        "/titles/by-external/{source}/{external_id}",
    } <= set(paths)
