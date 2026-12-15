import pytest

from katalogi.config import Settings


def test_reads_compose_style_env_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MONGO_INITDB_ROOT_USERNAME", "root")
    monkeypatch.setenv("MONGO_INITDB_ROOT_PASSWORD", "p@ss:word/1")
    monkeypatch.setenv("MONGO_HOST", "mongodb")
    monkeypatch.setenv("MIN_IMDB_VOTES", "5000")
    monkeypatch.setenv("TMDB_READ_ACCESS_TOKEN", "eyJ-test")

    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.min_imdb_votes == 5000
    assert settings.tmdb_read_access_token.get_secret_value() == "eyJ-test"
    # The password must be URL-escaped, or special characters break the URI.
    assert (
        settings.mongo_connection_uri()
        == "mongodb://root:p%40ss%3Aword%2F1@mongodb:27017/?authSource=admin"
    )


def test_full_mongo_uri_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MONGO_URI", "mongodb+srv://u:p@cluster.example.net/")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.mongo_connection_uri() == "mongodb+srv://u:p@cluster.example.net/"


def test_secrets_are_not_shown_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TMDB_READ_ACCESS_TOKEN", "eyJ-very-secret")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert "eyJ-very-secret" not in repr(settings)
