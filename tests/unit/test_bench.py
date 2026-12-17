import httpx
import pytest

from katalogi import bench

PAGE = {
    "items": [
        {"katalogi_id": "kt_0000000000000001", "ids": {"imdb": "tt0000001"}},
        {"katalogi_id": "kt_0000000000000002", "ids": {"imdb": None}},
    ],
    "next_cursor": None,
}


def fake_api(request: httpx.Request) -> httpx.Response:
    assert request.headers["X-API-Key"] == "k"
    if request.url.path == "/titles":
        return httpx.Response(200, json=PAGE)
    return httpx.Response(200, json={}, headers={"Server-Timing": "app;dur=4.5"})


@pytest.fixture(autouse=True)
def mock_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    real_client = httpx.Client

    def client(**kwargs: object) -> httpx.Client:
        return real_client(transport=httpx.MockTransport(fake_api), **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", client)  # bench uses httpx.Client: serve it fake_api


@pytest.mark.parametrize(
    ("p", "expected"), [(50, 50.0), (95, 95.0), (99, 99.0), (100, 100.0), (1, 1.0)]
)
def test_percentile_is_nearest_rank(p: float, expected: float) -> None:
    assert bench.percentile([float(v) for v in range(100, 0, -1)], p) == expected


def test_lookups_use_katalogi_and_imdb_ids() -> None:
    with httpx.Client(base_url="https://api.test", headers={"X-API-Key": "k"}) as client:
        paths = bench.lookup_paths(client, 10)
    assert paths == [
        "/titles/kt_0000000000000001",
        "/titles/by-external/imdb/tt0000001",
        "/titles/kt_0000000000000002",
    ]


def test_report_separates_client_and_app_time() -> None:
    report = bench.run("https://api.test", "k", requests=3)

    assert report.lookups == 3
    assert report.app_ms == {"p50": 4.5, "p95": 4.5, "p99": 4.5, "max": 4.5}
    assert set(report.client_ms) == {"p50", "p95", "p99", "max"}


def test_exit_code_says_whether_the_target_was_met() -> None:
    assert bench.main("https://api.test", "k", requests=3) == 0
    assert bench.main("https://api.test", "k", requests=3, target_p95_ms=0) == 1


def test_a_rate_limited_lookup_waits_and_is_retried() -> None:
    request = httpx.Request("GET", "https://api.test/titles/x")
    answers = [
        httpx.Response(429, headers={"Retry-After": "2"}, request=request),
        httpx.Response(200, headers={"Server-Timing": "app;dur=3.0"}, request=request),
    ]

    class Client:
        def get(self, path: str) -> httpx.Response:
            return answers.pop(0)

    waits: list[float] = []
    sample = bench.timed_get(Client(), "/titles/x", sleep=waits.append)  # type: ignore[arg-type]

    assert waits == [2.0]
    assert sample.app_ms == 3.0
