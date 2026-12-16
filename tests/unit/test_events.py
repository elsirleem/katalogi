import json
from concurrent.futures import Future
from datetime import date, datetime

from katalogi.events import PubSubPublisher, TitleChanged
from tests.conftest import load_fixture

SHAWSHANK = load_fixture("tmdb/movie_278.json")


def event() -> TitleChanged:
    return TitleChanged.from_payload(
        "movie",
        SHAWSHANK,
        imdb_id="tt0111161",
        ingest_date=date(2026, 12, 16),
        fetched_at=datetime(2026, 12, 16, 3, 0),
    )


def test_event_carries_the_parsed_tmdb_fields() -> None:
    e = event()

    assert (e.media, e.tmdb_id, e.imdb_id) == ("movie", 278, "tt0111161")
    assert e.tmdb.title_en == "The Shawshank Redemption"
    assert e.tmdb.year == 1994
    assert e.tmdb.directors and e.tmdb.directors[0].name == "Frank Darabont"


def test_event_round_trips_through_json() -> None:
    e = event()
    assert TitleChanged.model_validate_json(e.model_dump_json()) == e


class FakePubSub:
    def __init__(self) -> None:
        self.sent: list[tuple[str, bytes, dict[str, str]]] = []

    def publish(self, topic: str, data: bytes, **attrs: str) -> "Future[str]":
        self.sent.append((topic, data, attrs))
        future: Future[str] = Future()
        future.set_result(str(len(self.sent)))
        return future


def test_publisher_sends_json_with_filterable_attributes_and_flush_waits() -> None:
    client = FakePubSub()
    publisher = PubSubPublisher(client, "projects/p/topics/title-changed")

    publisher.publish(event())

    topic, data, attrs = client.sent[0]
    assert topic == "projects/p/topics/title-changed"
    assert json.loads(data)["tmdb_id"] == 278
    assert attrs == {"media": "movie", "tmdb_id": "278"}
    assert publisher.flush() == 1
    assert publisher.flush() == 0
