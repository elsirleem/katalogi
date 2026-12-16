from datetime import date

import httpx
import pytest

from katalogi.sources.tmdb import TITLE_APPENDS, TmdbClient, TmdbRef
from tests.conftest import load_fixture, no_sleep


def make_client(handler: httpx.MockTransport) -> TmdbClient:
    return TmdbClient(
        "test-token",
        base_url="https://tmdb.test/3",
        max_requests_per_second=1000,
        transport=handler,
        sleep=no_sleep,
    )


def test_get_title_sends_auth_and_appends_and_returns_payload() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=load_fixture("tmdb/movie_278.json"))

    with make_client(httpx.MockTransport(handler)) as client:
        payload = client.get_title("movie", 278)

    assert payload is not None
    assert payload["id"] == 278
    assert payload["external_ids"]["imdb_id"] == "tt0111161"
    request = seen[0]
    assert request.url.path == "/3/movie/278"
    assert request.url.params["append_to_response"] == TITLE_APPENDS
    assert request.url.params["language"] == "en-US"
    assert request.headers["Authorization"] == "Bearer test-token"


def test_get_title_returns_none_for_unknown_id() -> None:
    transport = httpx.MockTransport(
        lambda _: httpx.Response(404, json=load_fixture("tmdb/not_found.json"))
    )
    with make_client(transport) as client:
        assert client.get_title("movie", 999999999) is None


def test_rate_limited_request_is_retried() -> None:
    responses = iter(
        [
            httpx.Response(429, headers={"Retry-After": "0"}),
            httpx.Response(503),
            httpx.Response(200, json=load_fixture("tmdb/tv_1396.json")),
        ]
    )
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return next(responses)

    with make_client(httpx.MockTransport(handler)) as client:
        payload = client.get_title("tv", 1396)

    assert payload is not None
    assert payload["name"] == "Breaking Bad"
    assert calls == 3


def test_gives_up_after_max_attempts() -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(500))
    with make_client(transport) as client, pytest.raises(Exception, match="HTTP 500"):
        client.get_title("movie", 278)


def test_client_error_is_not_retried() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(401, json={"status_message": "Invalid API key"})

    with make_client(httpx.MockTransport(handler)) as client, pytest.raises(httpx.HTTPStatusError):
        client.get_title("movie", 278)
    assert calls == 1


@pytest.mark.parametrize(
    ("imdb_id", "expected"),
    [
        ("tt0111161", [TmdbRef("movie", 278)]),
        ("tt0903747", [TmdbRef("tv", 1396)]),
    ],
)
def test_find_by_imdb_id(imdb_id: str, expected: list[TmdbRef]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["external_source"] == "imdb_id"
        return httpx.Response(200, json=load_fixture(f"tmdb/find_{imdb_id}.json"))

    with make_client(httpx.MockTransport(handler)) as client:
        assert client.find_by_imdb_id(imdb_id) == expected


def test_changed_ids_follows_pagination() -> None:
    pages_requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        page = request.url.params["page"]
        pages_requested.append(page)
        return httpx.Response(200, json=load_fixture(f"tmdb/changes_page{page}.json"))

    with make_client(httpx.MockTransport(handler)) as client:
        ids = list(client.changed_ids("movie", date(2026, 12, 14), date(2026, 12, 15)))

    expected = [
        r["id"] for p in (1, 2) for r in load_fixture(f"tmdb/changes_page{p}.json")["results"]
    ]
    assert ids == expected
    assert pages_requested == ["1", "2"]


def test_empty_token_is_rejected() -> None:
    with pytest.raises(ValueError, match="TMDB_READ_ACCESS_TOKEN"):
        TmdbClient("")
