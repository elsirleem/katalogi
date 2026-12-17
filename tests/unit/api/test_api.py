import base64
import re
from collections.abc import Iterator, Sequence
from dataclasses import astuple
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from katalogi.api.app import create_app
from katalogi.api.search import SearchUnavailable
from katalogi.config import Settings
from katalogi.matching.golden import build_golden
from katalogi.matching.records import ImdbTitle, parse_tmdb
from katalogi.matching.resolve import Match
from katalogi.models import GoldenTitle, ProviderCount, Rating, Ratings, TitleSummary
from katalogi.serving.mongo import ExternalSource, Neighbour, Position, TitleFilter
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


def variant(n: int, imdb_votes: int | None) -> GoldenTitle:
    """Another title like SHAWSHANK, with its own id and IMDb vote count."""
    imdb = Rating(score=8.0, votes=imdb_votes) if imdb_votes is not None else None
    return SHAWSHANK.model_copy(
        update={"katalogi_id": f"kt_{n:016x}", "ratings": Ratings(imdb=imdb)}
    )


def list_key(votes: int | None, katalogi_id: str) -> tuple[bool, int, str]:
    """MongoDB's list order: most votes first, missing votes last, then katalogi_id."""
    return (votes is None, -(votes or 0), katalogi_id)


class FakeRepository:
    """Lists in the real order and pages like MongoDB, but records filters instead of applying
    them: the queries themselves are tested against MongoDB (tests/integration)."""

    def __init__(
        self,
        titles: list[GoldenTitle],
        healthy: bool = True,
        neighbours: dict[str, list[Neighbour]] | None = None,
    ) -> None:
        self.titles = {t.katalogi_id: t for t in titles}
        self.healthy = healthy
        self.neighbours = neighbours or {}
        self.filters: list[TitleFilter] = []
        self.pings = 0

    def get(self, katalogi_id: str) -> GoldenTitle | None:
        return self.titles.get(katalogi_id)

    def get_by_external(self, source: ExternalSource, external_id: str) -> GoldenTitle | None:
        for t in self.titles.values():
            if (source == "imdb" and t.ids.imdb == external_id) or (
                source == "tmdb_movie" and t.type == "movie" and str(t.ids.tmdb) == external_id
            ):
                return t
        return None

    def list_titles(
        self, title_filter: TitleFilter, after: Position | None, limit: int
    ) -> list[TitleSummary]:
        self.filters.append(title_filter)
        summaries = [TitleSummary.model_validate(t.model_dump()) for t in self.titles.values()]
        ordered = sorted(summaries, key=lambda t: list_key(*astuple(Position.of(t))))
        if after is not None:
            start = list_key(after.imdb_votes, after.katalogi_id)
            ordered = [t for t in ordered if list_key(*astuple(Position.of(t))) > start]
        return ordered[:limit]

    def providers(self) -> list[ProviderCount]:
        return [ProviderCount(provider="Netflix", titles=1)]

    def similar(self, katalogi_id: str) -> list[Neighbour] | None:
        return self.neighbours.get(katalogi_id, []) if katalogi_id in self.titles else None

    def summaries(self, katalogi_ids: Sequence[str]) -> list[TitleSummary]:
        return [
            TitleSummary.model_validate(self.titles[i].model_dump())
            for i in katalogi_ids
            if i in self.titles
        ]

    def ping(self) -> None:
        self.pings += 1
        if not self.healthy:
            raise ConnectionError("mongo down")


class FakeSearch:
    """Semantic search without BigQuery: fixed answers, or unavailable."""

    def __init__(self, hits: list[Neighbour] | None = None) -> None:
        self.hits = hits
        self.queries: list[tuple[str, int]] = []

    def nearest(self, query: str, limit: int) -> list[Neighbour]:
        self.queries.append((query, limit))
        if self.hits is None:
            raise SearchUnavailable("Search is over its usage limit; try again later")
        return self.hits[:limit]


def make_client(repository: FakeRepository, search: FakeSearch | None = None) -> TestClient:
    settings = Settings(_env_file=None, api_key=SecretStr(API_KEY), log_format="console")  # type: ignore[call-arg]
    return TestClient(create_app(settings, repository, search or FakeSearch([])))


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
        "/titles",
        "/titles/{katalogi_id}",
        "/titles/by-external/{source}/{external_id}",
        "/availability",
        "/availability/providers",
        "/titles/{katalogi_id}/similar",
        "/search/semantic",
    } <= set(paths)


def test_list_pages_through_every_title_once_in_vote_order() -> None:
    titles = [variant(1, 500), variant(2, 900), variant(3, 900), variant(4, None), variant(5, 100)]
    seen: list[str] = []
    pages = 0
    with make_client(FakeRepository(titles)) as c:
        c.headers["X-API-Key"] = API_KEY
        params: dict[str, str | int] = {"limit": 2}
        while True:
            body = c.get("/titles", params=params).json()
            pages += 1
            seen += [t["katalogi_id"] for t in body["items"]]
            if body["next_cursor"] is None:
                break
            params["cursor"] = body["next_cursor"]

    assert pages == 3
    assert seen == [f"kt_{n:016x}" for n in (2, 3, 1, 5, 4)]


def test_list_items_are_summaries(client: TestClient) -> None:
    item = client.get("/titles").json()["items"][0]
    assert item["title"]["fi"] == "Rita Hayworth - avain pakoon"
    assert "people" not in item
    assert "overview" not in item


def test_list_passes_every_filter_to_the_repository() -> None:
    repository = FakeRepository([SHAWSHANK])
    with make_client(repository) as c:
        c.headers["X-API-Key"] = API_KEY
        response = c.get(
            "/titles",
            params={
                "q": "shawshank",
                "type": "movie",
                "year_from": 1990,
                "year_to": 2000,
                "genre": "Drama",
            },
        )
        c.get("/availability", params={"provider": "Netflix", "type": "flatrate"})
        c.get("/availability")

    assert response.status_code == 200
    assert repository.filters == [
        TitleFilter(q="shawshank", type="movie", year_from=1990, year_to=2000, genre="Drama"),
        TitleFilter(provider="Netflix", availability="flatrate", available=True),
        TitleFilter(available=True),
    ]


# Well-formed base64 JSON, but the id inside is not a katalogi_id.
BAD_CURSOR = base64.urlsafe_b64encode(b'[10,"tt0111161"]').decode()


@pytest.mark.parametrize(
    "path",
    [
        "/titles?limit=0",
        "/titles?limit=101",
        "/titles?type=episode",
        "/titles?year_from=2000&year_to=1990",
        "/titles?cursor=not-a-cursor",
        f"/titles?cursor={BAD_CURSOR}",
        "/availability?region=SE",
        "/availability?type=stream",
        "/availability/providers?region=SE",
    ],
)
def test_list_input_is_validated(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


@pytest.mark.parametrize("path", ["/titles", "/availability", "/availability/providers"])
def test_lists_need_a_valid_api_key(path: str) -> None:
    with make_client(FakeRepository([SHAWSHANK])) as c:
        assert c.get(path).status_code == 401


def test_providers_are_listed(client: TestClient) -> None:
    assert client.get("/availability/providers").json() == [{"provider": "Netflix", "titles": 1}]


def test_responses_say_how_long_the_app_took(client: TestClient) -> None:
    timing = client.get(f"/titles/{SHAWSHANK.katalogi_id}").headers["Server-Timing"]
    assert re.fullmatch(r"app;dur=\d+(\.\d+)?", timing)


def test_health_pings_mongodb_at_most_once_per_interval() -> None:
    repository = FakeRepository([])
    with make_client(repository) as c:
        for _ in range(5):
            assert c.get("/health").status_code == 200
    assert repository.pings == 1


NEIGHBOURS = [
    Neighbour("kt_0000000000000002", 0.91),
    Neighbour("kt_0000000000000009", 0.9),
    Neighbour("kt_0000000000000001", 0.85),
]


def api(repository: FakeRepository, search: FakeSearch | None = None) -> TestClient:
    c = make_client(repository, search)
    c.headers["X-API-Key"] = API_KEY
    return c


def test_similar_titles_come_nearest_first_with_their_scores() -> None:
    titles = [SHAWSHANK, variant(1, 500), variant(2, 900)]  # kt_..09 is unknown: skipped
    with api(FakeRepository(titles, neighbours={SHAWSHANK.katalogi_id: NEIGHBOURS})) as c:
        body = c.get(f"/titles/{SHAWSHANK.katalogi_id}/similar").json()
        top = c.get(f"/titles/{SHAWSHANK.katalogi_id}/similar", params={"limit": 1}).json()

    assert body["katalogi_id"] == SHAWSHANK.katalogi_id
    assert [(t["katalogi_id"], t["score"]) for t in body["items"]] == [
        ("kt_0000000000000002", 0.91),
        ("kt_0000000000000001", 0.85),
    ]
    assert body["items"][0]["title"]["original"] == "The Shawshank Redemption"
    assert [t["katalogi_id"] for t in top["items"]] == ["kt_0000000000000002"]


def test_similar_titles_of_an_unknown_title_is_a_404(client: TestClient) -> None:
    response = client.get("/titles/kt_0000000000000000/similar")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_semantic_search_returns_titles_with_scores() -> None:
    search = FakeSearch([Neighbour(SHAWSHANK.katalogi_id, 0.72)])
    with api(FakeRepository([SHAWSHANK]), search) as c:
        body = c.get("/search/semantic", params={"q": "prison escape drama", "limit": 5}).json()

    assert body["query"] == "prison escape drama"
    assert [(t["ids"]["imdb"], t["score"]) for t in body["items"]] == [("tt0111161", 0.72)]
    assert search.queries == [("prison escape drama", 5)]


def test_semantic_search_over_its_limit_is_a_503() -> None:
    with api(FakeRepository([SHAWSHANK]), FakeSearch(None)) as c:
        response = c.get("/search/semantic", params={"q": "anything at all"})
    assert response.status_code == 503
    assert response.json()["error"] == {
        "code": "unavailable",
        "message": "Search is over its usage limit; try again later",
        "request_id": response.headers["X-Request-ID"],
    }


@pytest.mark.parametrize(
    "path",
    [
        "/search/semantic",
        "/search/semantic?q=a",
        "/search/semantic?q=ok&limit=21",
        f"/titles/{SHAWSHANK.katalogi_id}/similar?limit=11",
    ],
)
def test_ai_endpoint_input_is_validated(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 422


@pytest.mark.parametrize(
    "path", ["/search/semantic?q=crime", f"/titles/{SHAWSHANK.katalogi_id}/similar"]
)
def test_ai_endpoints_need_a_valid_api_key(path: str) -> None:
    with make_client(FakeRepository([SHAWSHANK])) as c:
        assert c.get(path).status_code == 401
