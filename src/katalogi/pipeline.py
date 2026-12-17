"""Pipeline steps: each opens the clients and stores it needs, runs one job, closes them.

STORAGE_BACKEND picks where raw data goes: the local MariaDB, or GCS + BigQuery. The
ingest steps are the same for both. Matching differs: locally the `build` step does it in
Python; in the cloud dbt does it in BigQuery (see dbt/).
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date

from katalogi.config import Settings
from katalogi.events import EventPublisher, NullPublisher, PubSubPublisher
from katalogi.ingest import imdb as imdb_ingest
from katalogi.ingest import tmdb as tmdb_ingest
from katalogi.ingest import wikidata as wikidata_ingest
from katalogi.marts import golden_titles_table, similar_titles_table
from katalogi.matching import build as build_job
from katalogi.serving import publish as publish_job
from katalogi.serving.mongo import MongoTitleRepository
from katalogi.sources.imdb import ImdbDatasets
from katalogi.sources.tmdb import TmdbClient
from katalogi.sources.wikidata import WikidataClient
from katalogi.storage.base import RawStore
from katalogi.storage.mariadb import MariaDbStore

Step = Callable[[Settings, date], None]


@contextmanager
def open_raw_store(settings: Settings) -> Iterator[RawStore]:
    if settings.storage_backend == "gcp":
        from katalogi.storage.gcp import GcpRawStore  # only cloud runs need the GCP clients

        with GcpRawStore.connect(settings) as gcp_store:
            yield gcp_store
    else:
        with MariaDbStore.connect(settings) as maria_store:
            maria_store.ensure_schema()
            yield maria_store


def event_publisher(settings: Settings) -> EventPublisher:
    if settings.title_changed_topic:
        return PubSubPublisher.create(settings.gcp_project_id, settings.title_changed_topic)
    return NullPublisher()


def ingest_imdb(settings: Settings, run_date: date) -> None:
    with (
        open_raw_store(settings) as store,
        ImdbDatasets(
            base_url=settings.imdb_base_url, user_agent=settings.http_user_agent
        ) as datasets,
    ):
        imdb_ingest.run(settings, store, datasets, run_date)


def ingest_wikidata(settings: Settings, run_date: date) -> None:
    with (
        open_raw_store(settings) as store,
        WikidataClient(
            sparql_url=settings.wikidata_sparql_url, user_agent=settings.http_user_agent
        ) as client,
    ):
        wikidata_ingest.run(settings, store, client, run_date)


def ingest_tmdb(settings: Settings, run_date: date) -> None:
    with (
        open_raw_store(settings) as store,
        TmdbClient(
            settings.tmdb_read_access_token.get_secret_value(),
            base_url=settings.tmdb_base_url,
            max_requests_per_second=settings.tmdb_max_requests_per_second,
            user_agent=settings.http_user_agent,
        ) as client,
    ):
        tmdb_ingest.run(settings, store, client, run_date, event_publisher(settings))


def build(settings: Settings, run_date: date) -> None:
    if settings.storage_backend != "mariadb":
        raise RuntimeError("build runs on the local stack; in the cloud, dbt builds the records")
    with (
        MariaDbStore.connect(settings) as store,
        MongoTitleRepository.from_settings(settings) as repository,
    ):
        store.ensure_schema()
        build_job.run(settings, store, repository, run_date)


def publish(settings: Settings, run_date: date) -> None:
    if not settings.gcp_project_id:
        raise RuntimeError("publish reads the BigQuery marts: set GCP_PROJECT_ID")
    from google.cloud import bigquery  # only cloud runs need the GCP clients

    client = bigquery.Client(project=settings.gcp_project_id, location=settings.gcp_location)
    table = golden_titles_table(settings.gcp_project_id, settings.bigquery_marts_dataset)
    similar = similar_titles_table(settings.gcp_project_id, settings.bigquery_marts_dataset)
    try:
        with MongoTitleRepository.from_settings(settings) as repository:
            publish_job.run(
                client,
                table,
                repository,
                similar_table=similar,
                max_removed_fraction=settings.publish_max_removed_fraction,
            )
    finally:
        client.close()  # type: ignore[no-untyped-call]


def ai_overviews(settings: Settings, run_date: date) -> None:
    if not settings.gcp_project_id:
        raise RuntimeError("ai-overviews reads and writes BigQuery: set GCP_PROJECT_ID")
    from google.cloud import bigquery  # only cloud runs need the GCP clients

    from katalogi.ai import overviews

    project = settings.gcp_project_id
    client = bigquery.Client(project=project, location=settings.gcp_location)
    store = overviews.BigQueryOverviewStore(
        client,
        golden_table=golden_titles_table(project, settings.bigquery_marts_dataset),
        overviews_table=f"{project}.{settings.bigquery_ai_dataset}.fi_overviews",
    )
    try:
        overviews.run(
            store,
            overviews.CloudTranslator(project),
            per_run=settings.ai_overviews_per_run,
            monthly_characters=settings.ai_translation_monthly_characters,
        )
    finally:
        client.close()  # type: ignore[no-untyped-call]


STEPS: dict[str, tuple[Step, str]] = {
    "ingest-imdb": (ingest_imdb, "Download IMDb dumps and load in-scope titles"),
    "ingest-wikidata": (ingest_wikidata, "Look up Wikidata ids for those titles"),
    "ingest-tmdb": (ingest_tmdb, "Fetch TMDB details (Finnish text, people, availability)"),
    "build": (build, "Local only: match sources and publish golden records to MongoDB"),
    "ai-overviews": (ai_overviews, "Cloud only: machine-translate missing Finnish overviews"),
    "publish": (publish, "Cloud only: copy marts.golden_titles (built by dbt) to MongoDB"),
}
# `katalogi run`: the local pipeline. Wikidata goes before TMDB: it supplies most TMDB ids.
# In the cloud, a workflow runs the ingest steps, then dbt, then publish (docs/adr/0007).
LOCAL_RUN = ("ingest-imdb", "ingest-wikidata", "ingest-tmdb", "build")
