"""The API as deployed in dev, with the real data. Run with `make test-dev` (or in deploy.yml).

These only read, so they're safe to run against a live environment at any time.
"""

import os
import re
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

pytestmark = pytest.mark.dev

SHAWSHANK_IMDB = "tt0111161"  # the brief's example film


@pytest.fixture(scope="module")
def api() -> Iterator[httpx.Client]:
    url, key = os.environ.get("KATALOGI_API_URL"), os.environ.get("KATALOGI_API_KEY")
    if not (url and key):
        pytest.fail("Set KATALOGI_API_URL and KATALOGI_API_KEY (make test-dev does)")
    # A generous timeout: the first request may wait for a cold start.
    with httpx.Client(base_url=url, headers={"X-API-Key": key}, timeout=30) as client:
        yield client


def get(api: httpx.Client, path: str, **params: Any) -> Any:
    response = api.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_health_reports_mongodb_ok(api: httpx.Client) -> None:
    assert get(api, "/health") == {"status": "ok", "checks": {"mongodb": "ok"}}


def test_data_endpoints_need_the_key(api: httpx.Client) -> None:
    response = httpx.get(str(api.base_url.join("/titles")), timeout=30)  # no key header
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


def test_a_known_film_has_its_finnish_title(api: httpx.Client) -> None:
    film = get(api, f"/titles/by-external/imdb/{SHAWSHANK_IMDB}")
    assert film["title"]["fi"]
    assert re.fullmatch(r"kt_[0-9a-f]{16}", film["katalogi_id"])
    assert get(api, f"/titles/{film['katalogi_id']}") == film
    assert get(api, f"/titles/by-external/tmdb_movie/{film['ids']['tmdb']}") == film


def test_unknown_title_uses_the_error_format(api: httpx.Client) -> None:
    response = api.get("/titles/kt_0000000000000000", headers={"X-Request-ID": "dev-test-404"})
    assert response.status_code == 404
    assert response.json()["error"] == {
        "code": "not_found",
        "message": "No title with id kt_0000000000000000",
        "request_id": "dev-test-404",
    }


def test_pages_are_disjoint_and_most_voted_first(api: httpx.Client) -> None:
    first = get(api, "/titles", limit=50)
    second = get(api, "/titles", limit=50, cursor=first["next_cursor"])
    items = first["items"] + second["items"]
    votes = [t["ratings"]["imdb"]["votes"] for t in items]

    assert len({t["katalogi_id"] for t in items}) == 100
    assert votes == sorted(votes, reverse=True)


def test_filters_narrow_the_list(api: httpx.Client) -> None:
    series = get(api, "/titles", type="series", year_from=2010, limit=20)["items"]
    assert series
    assert all(t["type"] == "series" and t["year"] >= 2010 for t in series)

    found = get(api, "/titles", q="shawshank redemption")["items"]
    assert SHAWSHANK_IMDB in {t["ids"]["imdb"] for t in found}


def test_availability_by_provider(api: httpx.Client) -> None:
    providers = get(api, "/availability/providers")
    assert providers
    assert all(p["titles"] > 0 for p in providers)

    name = providers[0]["provider"]
    titles = get(api, "/availability", provider=name, limit=10)["items"]
    assert len(titles) == min(10, providers[0]["titles"])
    assert all(name in {a["provider"] for a in t["availability_fi"]} for t in titles)


def test_similar_titles_are_ranked_neighbours(api: httpx.Client) -> None:
    film = get(api, f"/titles/by-external/imdb/{SHAWSHANK_IMDB}")
    similar = get(api, f"/titles/{film['katalogi_id']}/similar")["items"]
    scores = [t["score"] for t in similar]

    assert len(similar) == 10
    assert film["katalogi_id"] not in {t["katalogi_id"] for t in similar}
    assert scores == sorted(scores, reverse=True)
    assert all(0 < s <= 1 for s in scores)


def test_semantic_search_finds_a_film_by_its_plot(api: httpx.Client) -> None:
    hits = get(
        api, "/search/semantic", q="a banker wrongly jailed for murder plans his escape", limit=5
    )["items"]
    assert SHAWSHANK_IMDB in {t["ids"]["imdb"] for t in hits}
