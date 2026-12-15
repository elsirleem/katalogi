"""Pipeline steps: each opens the clients and stores it needs, runs one job, closes them."""

from collections.abc import Callable
from datetime import date

from katalogi.config import Settings
from katalogi.ingest import imdb as imdb_ingest
from katalogi.ingest import tmdb as tmdb_ingest
from katalogi.ingest import wikidata as wikidata_ingest
from katalogi.matching import build as build_job
from katalogi.serving.mongo import MongoTitleRepository
from katalogi.sources.imdb import ImdbDatasets
from katalogi.sources.tmdb import TmdbClient
from katalogi.sources.wikidata import WikidataClient
from katalogi.storage.mariadb import MariaDbStore

Step = Callable[[Settings, date], None]


def ingest_imdb(settings: Settings, run_date: date) -> None:
    with (
        MariaDbStore.connect(settings) as store,
        ImdbDatasets(
            base_url=settings.imdb_base_url, user_agent=settings.http_user_agent
        ) as datasets,
    ):
        store.ensure_schema()
        imdb_ingest.run(settings, store, datasets, run_date)


def ingest_wikidata(settings: Settings, run_date: date) -> None:
    with (
        MariaDbStore.connect(settings) as store,
        WikidataClient(
            sparql_url=settings.wikidata_sparql_url, user_agent=settings.http_user_agent
        ) as client,
    ):
        store.ensure_schema()
        wikidata_ingest.run(settings, store, client, run_date)


def ingest_tmdb(settings: Settings, run_date: date) -> None:
    with (
        MariaDbStore.connect(settings) as store,
        TmdbClient(
            settings.tmdb_read_access_token.get_secret_value(),
            base_url=settings.tmdb_base_url,
            max_requests_per_second=settings.tmdb_max_requests_per_second,
            user_agent=settings.http_user_agent,
        ) as client,
    ):
        store.ensure_schema()
        tmdb_ingest.run(settings, store, client, run_date)


def build(settings: Settings, run_date: date) -> None:
    with (
        MariaDbStore.connect(settings) as store,
        MongoTitleRepository.from_settings(settings) as repository,
    ):
        store.ensure_schema()
        build_job.run(settings, store, repository, run_date)


# In run order. Wikidata goes before TMDB because it supplies most TMDB ids.
STEPS: dict[str, tuple[Step, str]] = {
    "ingest-imdb": (ingest_imdb, "Download IMDb dumps and load in-scope titles"),
    "ingest-wikidata": (ingest_wikidata, "Look up Wikidata ids for those titles"),
    "ingest-tmdb": (ingest_tmdb, "Fetch TMDB details (Finnish text, people, availability)"),
    "build": (build, "Match sources and publish golden records to MongoDB"),
}
