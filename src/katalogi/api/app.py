"""FastAPI application factory. Run with: uvicorn katalogi.api.app:create_app --factory"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import Depends, FastAPI
from pymongo.errors import PyMongoError

from katalogi import __version__
from katalogi.api.deps import request_context, require_api_key
from katalogi.api.errors import install_error_handlers
from katalogi.api.health import MongoCheck
from katalogi.api.limits import RateLimiter, limits
from katalogi.api.routes import (
    availability_router,
    health_router,
    search_router,
    titles_router,
)
from katalogi.api.search import BigQuerySemanticSearch, SemanticSearch
from katalogi.config import Settings, get_settings
from katalogi.log import configure_logging
from katalogi.serving.mongo import MongoTitleRepository, TitleRepository

log = structlog.get_logger("katalogi.api")

DESCRIPTION = """
Golden records for movies and series, merged from TMDB, IMDb and Wikidata.

Send your key in the `X-API-Key` header. Every response carries an `X-Request-ID`;
send your own to correlate logs.

Each caller has a limit on requests a minute, and a lower one for semantic search. Over a
limit, the answer is 429 with a `Retry-After` header.
"""


def create_app(
    settings: Settings | None = None,
    repository: TitleRepository | None = None,
    search: SemanticSearch | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    if not settings.api_key.get_secret_value():
        raise RuntimeError("API_KEY is not set: the API will not start without one")
    configure_logging(settings.log_level, settings.log_format)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if repository is not None:  # injected (tests)
            app.state.repository = repository
            yield
            return
        mongo = MongoTitleRepository.from_settings(settings)
        try:
            # The list queries need their indexes, so don't wait for the next publish to make
            # them. Not fatal: /health reports MongoDB, and the next start or publish retries.
            mongo.ensure_indexes()
        except PyMongoError as exc:
            log.warning("ensure_indexes_failed", error=str(exc))
        app.state.repository = mongo
        try:
            yield
        finally:
            mongo.close()

    app = FastAPI(
        title="Katalogi API", version=__version__, description=DESCRIPTION, lifespan=lifespan
    )
    app.state.settings = settings
    app.state.mongo_check = MongoCheck()
    app.state.semantic_search = search or BigQuerySemanticSearch(settings)
    # Added first, so it runs inside request_context: a 429 still gets its request id.
    app.middleware("http")(
        RateLimiter(limits(settings.rate_limit_per_minute, settings.semantic_search_per_minute))
    )
    app.middleware("http")(request_context)
    install_error_handlers(app)
    app.include_router(health_router)
    app.include_router(titles_router, dependencies=[Depends(require_api_key)])
    app.include_router(availability_router, dependencies=[Depends(require_api_key)])
    app.include_router(search_router, dependencies=[Depends(require_api_key)])
    return app
