from urllib.parse import parse_qs

import httpx
import pytest

from katalogi.sources.wikidata import WikidataClient, WikidataIds, build_query
from tests.conftest import load_fixture, no_sleep


def test_lookup_posts_query_and_parses_rows() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=load_fixture("wikidata/sparql_imdb_lookup.json"))

    with WikidataClient(
        sparql_url="https://wdqs.test/sparql",
        user_agent="katalogi-test/1.0",
        transport=httpx.MockTransport(handler),
        sleep=no_sleep,
    ) as client:
        rows = client.lookup_imdb_ids(["tt0111161", "tt0903747", "tt9999999999"])

    assert sorted(rows, key=lambda r: r.imdb_id) == [
        WikidataIds("Q172241", "tt0111161", tmdb_movie_id=278, countries=("US",)),
        WikidataIds("Q1079", "tt0903747", tmdb_tv_id=1396, countries=("US",)),
    ]
    request = seen[0]
    assert request.headers["User-Agent"] == "katalogi-test/1.0"
    query = parse_qs(request.content.decode())["query"][0]
    assert '"tt0111161" "tt0903747" "tt9999999999"' in query


def test_empty_input_makes_no_request() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise AssertionError("no request expected")

    with WikidataClient(transport=httpx.MockTransport(handler), sleep=no_sleep) as client:
        assert client.lookup_imdb_ids([]) == []


def test_build_query_rejects_anything_but_imdb_ids() -> None:
    with pytest.raises(ValueError, match="Not IMDb title ids"):
        build_query(['tt0111161" } DELETE {'])
