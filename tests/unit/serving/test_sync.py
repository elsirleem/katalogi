import base64
from datetime import UTC, datetime
from typing import Any

from fastapi.testclient import TestClient

from katalogi.config import Settings
from katalogi.events import TmdbSnapshot
from katalogi.models import TitleType
from katalogi.serving.sync import handle, tmdb_fields
from katalogi.serving.sync_app import create_app
from tests.unit.test_events import event


class FakeStore:
    def __init__(self, applies: bool = True, error: Exception | None = None) -> None:
        self.applies, self.error = applies, error
        self.calls: list[tuple[TitleType, int, datetime, dict[str, Any]]] = []

    def apply_tmdb_update(
        self, title_type: TitleType, tmdb_id: int, fetched_at: datetime, fields: dict[str, Any]
    ) -> bool:
        if self.error:
            raise self.error
        self.calls.append((title_type, tmdb_id, fetched_at, fields))
        return self.applies


def test_only_tmdb_owned_fields_are_set() -> None:
    fields = tmdb_fields(event().tmdb)

    assert fields["title.en"] == "The Shawshank Redemption"
    assert fields["people.directors"][0] == {"name": "Frank Darabont", "tmdb_id": 4027}
    assert fields["ratings.tmdb"]["votes"] > 0
    # IMDb or Wikidata own these: they wait for the daily publish.
    for path in ("title.original", "year", "runtime_min", "genres", "countries", "ratings.imdb"):
        assert path not in fields


def test_missing_tmdb_titles_keep_the_records_fallback() -> None:
    fields = tmdb_fields(TmdbSnapshot(overview_en="Text"))

    assert "title.en" not in fields
    assert "title.fi" not in fields
    assert "overview.fi" not in fields  # a generated Finnish overview survives
    assert fields["overview.en"] == "Text"
    assert fields["ratings.tmdb"] is None
    assert fields["availability_fi"] == []


def test_a_finnish_overview_from_tmdb_replaces_a_generated_one() -> None:
    fields = tmdb_fields(TmdbSnapshot(overview_fi="Teksti"))
    assert (fields["overview.fi"], fields["overview.fi_ai_generated"]) == ("Teksti", False)


def test_handle_updates_by_type_and_tmdb_id_with_fetch_time_in_utc() -> None:
    store = FakeStore()

    assert handle(event(), store) == "applied"

    title_type, tmdb_id, fetched_at, _ = store.calls[0]
    assert (title_type, tmdb_id) == ("movie", 278)
    assert fetched_at == datetime(2026, 12, 16, 3, 0, tzinfo=UTC)


def test_handle_reports_stale_or_unknown_titles_as_skipped() -> None:
    assert handle(event(), FakeStore(applies=False)) == "skipped"


def push(client: TestClient, data: bytes) -> int:
    body = {"message": {"data": base64.b64encode(data).decode(), "messageId": "1"}}
    return client.post("/events/title-changed", json=body).status_code


def app_client(store: FakeStore) -> TestClient:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    return TestClient(create_app(settings, store=store), raise_server_exceptions=False)


def test_push_endpoint_acks_handled_events() -> None:
    store = FakeStore()
    with app_client(store) as client:
        assert push(client, event().model_dump_json().encode()) == 204
    assert len(store.calls) == 1


def test_push_endpoint_acks_and_drops_unreadable_messages() -> None:
    store = FakeStore()
    with app_client(store) as client:
        assert push(client, b"not json") == 204
        assert push(client, b'{"schema_version": 2}') == 204
    assert store.calls == []


def test_push_endpoint_fails_on_store_errors_so_pubsub_retries() -> None:
    with app_client(FakeStore(error=ConnectionError("mongo down"))) as client:
        assert push(client, event().model_dump_json().encode()) == 500
