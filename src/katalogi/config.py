"""Runtime settings, read from environment variables and a local .env file."""

from functools import lru_cache
from pathlib import Path
from typing import Literal, Self
from urllib.parse import quote_plus

from pydantic import AliasChoices, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        validate_by_name=True,
        validate_by_alias=True,
    )

    # --- Logging ---
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # "auto" = readable output in a terminal, JSON otherwise (containers, CI).
    log_format: Literal["auto", "json", "console"] = "auto"

    # --- Dataset scope ---
    min_imdb_votes: int = Field(default=1000, ge=0)
    # Max titles per run, most-voted first. 0 = no cap (full scope, ~1-2 h of TMDB calls).
    ingest_limit: int = Field(default=3000, ge=0)
    data_dir: Path = Path("data")

    # --- Sources ---
    http_user_agent: str = "katalogi/0.1 (+https://github.com/elsirleem/katalogi)"

    tmdb_read_access_token: SecretStr = SecretStr("")
    tmdb_base_url: str = "https://api.themoviedb.org/3"
    # TMDB allows ~40 req/s; the brief says stay well under it.
    tmdb_max_requests_per_second: float = Field(default=20.0, gt=0, le=35)
    tmdb_workers: int = Field(default=8, ge=1, le=32)

    imdb_base_url: str = "https://datasets.imdbws.com"

    wikidata_sparql_url: str = "https://query.wikidata.org/sparql"
    wikidata_batch_size: int = Field(default=250, ge=1, le=500)

    # Daily mode: only refetch titles TMDB's /changes lists since the last run, plus titles
    # not fetched before. Off locally, where every run refetches everything.
    tmdb_incremental: bool = False

    # --- Where raw data goes: the local MariaDB, or GCS + BigQuery ---
    storage_backend: Literal["mariadb", "gcp"] = "mariadb"
    gcp_project_id: str = ""
    gcp_location: str = "europe-north1"
    raw_bucket: str = ""
    bigquery_raw_dataset: str = "raw"
    bigquery_marts_dataset: str = "marts"
    # Pub/Sub topic for title-changed events. Empty: events are not published.
    title_changed_topic: str = ""

    # --- AI (Phase 5, ADR-0010) ---
    bigquery_ai_dataset: str = "ai"
    # The brief's cap on AI calls per run: Finnish overviews translated by ai-overviews.
    ai_overviews_per_run: int = Field(default=50, ge=0, le=500)
    # Stop translating for the month here: Cloud Translation's free tier is 500,000.
    ai_translation_monthly_characters: int = Field(default=400_000, ge=0, le=500_000)
    # A semantic search query that would bill more than this fails instead (~20 MB today).
    semantic_search_max_bytes_billed: int = Field(default=100 * 2**20, gt=0)

    # --- Public API limits, per caller and instance (ADR-0011); 0 turns one off ---
    rate_limit_per_minute: int = Field(default=60, ge=0)
    semantic_search_per_minute: int = Field(default=10, ge=0)

    # publish deletes titles the build no longer has, but refuses to delete more than this
    # share of the served titles in one run: more likely a broken build than churn.
    publish_max_removed_fraction: float = Field(default=0.1, ge=0, le=1)

    # --- budget-guard (ADR-0011) ---
    # The Cloud Run service it makes private: projects/<p>/locations/<r>/services/<name>.
    budget_guard_service: str = ""
    # The share of the budget that trips it: 1.0 = when the month's cost reaches the budget.
    budget_guard_at: float = Field(default=1.0, gt=0)

    # --- Entity resolution ---
    match_min_confidence: float = Field(default=0.85, ge=0, le=1)

    # --- MariaDB (raw + staging) ---
    mariadb_host: str = "127.0.0.1"
    mariadb_port: int = 3306
    mariadb_user: str = "katalogi"
    mariadb_password: SecretStr = SecretStr("")
    mariadb_database: str = "katalogi"

    # --- MongoDB (golden records) ---
    # A full URI (e.g. MongoDB Atlas) wins; otherwise one is built from the parts below.
    mongo_uri: SecretStr = SecretStr("")
    mongo_host: str = "127.0.0.1"
    mongo_port: int = 27017
    mongo_user: str = Field(
        default="katalogi",
        validation_alias=AliasChoices("MONGO_USER", "MONGO_INITDB_ROOT_USERNAME"),
    )
    mongo_password: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices("MONGO_PASSWORD", "MONGO_INITDB_ROOT_PASSWORD"),
    )
    mongo_database: str = "katalogi"

    # --- API ---
    api_key: SecretStr = SecretStr("")

    @model_validator(mode="after")
    def _check_gcp(self) -> Self:
        if self.storage_backend == "gcp" and not (self.gcp_project_id and self.raw_bucket):
            raise ValueError("STORAGE_BACKEND=gcp needs GCP_PROJECT_ID and RAW_BUCKET")
        return self

    def mongo_connection_uri(self) -> str:
        if uri := self.mongo_uri.get_secret_value():
            return uri
        user = quote_plus(self.mongo_user)
        password = quote_plus(self.mongo_password.get_secret_value())
        return f"mongodb://{user}:{password}@{self.mongo_host}:{self.mongo_port}/?authSource=admin"

    def raw_dir(self, source: str) -> Path:
        return self.data_dir / "raw" / source


@lru_cache
def get_settings() -> Settings:
    return Settings()
