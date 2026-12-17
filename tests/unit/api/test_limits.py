import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from starlette.requests import Request

from katalogi.api.app import create_app
from katalogi.api.limits import Limit, TokenBuckets, client_ip, limits
from katalogi.config import Settings
from tests.unit.api.test_api import API_KEY, FakeRepository, FakeSearch


def test_a_bucket_allows_a_burst_then_refills_at_the_rate() -> None:
    now = [0.0]
    buckets = TokenBuckets(per_minute=3, clock=lambda: now[0])

    assert [buckets.take("a") for _ in range(3)] == [0, 0, 0]
    assert buckets.take("a") == pytest.approx(20)  # one token every 20 s
    assert buckets.take("b") == 0  # callers are counted apart

    now[0] = 20
    assert buckets.take("a") == 0
    assert buckets.take("a") == pytest.approx(20)


def test_a_refused_request_costs_nothing() -> None:
    now = [0.0]
    buckets = TokenBuckets(per_minute=1, clock=lambda: now[0])
    buckets.take("a")
    for _ in range(5):
        buckets.take("a")  # refused
    now[0] = 60
    assert buckets.take("a") == 0


def test_buckets_forget_the_least_recently_seen_callers() -> None:
    buckets = TokenBuckets(per_minute=1, max_keys=2, clock=lambda: 0.0)
    for key in ("a", "b", "c"):  # "a" is dropped when "c" arrives
        buckets.take(key)
    assert buckets.take("a") == 0
    assert buckets.take("c") > 0


def request_with(forwarded_for: str | None, peer: str = "10.0.0.1") -> Request:
    headers = [(b"x-forwarded-for", forwarded_for.encode())] if forwarded_for is not None else []
    return Request({"type": "http", "headers": headers, "client": (peer, 1234)})


@pytest.mark.parametrize(
    ("forwarded_for", "expected"),
    [
        ("203.0.113.7", "203.0.113.7"),
        ("1.2.3.4, 203.0.113.7", "203.0.113.7"),  # the left entry is the caller's own claim
        ("", "10.0.0.1"),
        (None, "10.0.0.1"),
    ],
)
def test_the_caller_is_the_address_cloud_run_appended(
    forwarded_for: str | None, expected: str
) -> None:
    assert client_ip(request_with(forwarded_for)) == expected


def test_a_zero_limit_is_off() -> None:
    assert limits(60, 0) == [Limit("requests", 60)]


def limited_client(per_minute: int, search_per_minute: int) -> TestClient:
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        api_key=SecretStr(API_KEY),
        log_format="console",
        rate_limit_per_minute=per_minute,
        semantic_search_per_minute=search_per_minute,
    )
    return TestClient(create_app(settings, FakeRepository([]), FakeSearch([])))


def test_over_the_limit_the_api_answers_429_in_the_usual_error_shape() -> None:
    caller = {"X-Forwarded-For": "203.0.113.7"}
    with limited_client(per_minute=2, search_per_minute=0) as client:
        assert [client.get("/health", headers=caller).status_code for _ in range(2)] == [200, 200]
        response = client.get("/titles", headers=caller)

        assert response.status_code == 429
        assert int(response.headers["Retry-After"]) == 30
        assert response.headers["X-Request-ID"]
        assert response.json()["error"]["code"] == "rate_limited"
        # Someone else isn't affected, and claiming another address doesn't help.
        other = {"X-Forwarded-For": "198.51.100.1"}
        assert client.get("/health", headers=other).status_code == 200
        spoofed = {"X-Forwarded-For": "198.51.100.9, 203.0.113.7"}
        assert client.get("/health", headers=spoofed).status_code == 429


def test_semantic_search_has_its_own_lower_limit() -> None:
    headers = {"X-API-Key": API_KEY, "X-Forwarded-For": "203.0.113.7"}
    search = {"q": "crime"}
    with limited_client(per_minute=10, search_per_minute=1) as client:
        assert client.get("/search/semantic", params=search, headers=headers).status_code == 200
        response = client.get("/search/semantic", params=search, headers=headers)
        assert response.status_code == 429
        assert "this endpoint" in response.json()["error"]["message"]
        assert client.get("/titles", headers=headers).status_code == 200
