"""serving-sync service: the Pub/Sub push endpoint for title-changed events.

Run with: uvicorn katalogi.serving.sync_app:create_app --factory

Pub/Sub pushes each message with an OIDC token, and Cloud Run checks it: only the push
service account may invoke this service, so the app has no auth of its own.

A 2xx response acks the message. That covers applied and skipped events, and unreadable ones:
retrying can't fix a bad message, so it is logged and dropped. Any other failure (MongoDB
unreachable, say) is a 500, and Pub/Sub retries with backoff.
"""

import base64
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from katalogi import __version__
from katalogi.config import Settings, get_settings
from katalogi.events import TitleChanged
from katalogi.log import configure_logging
from katalogi.serving.mongo import MongoTitleRepository
from katalogi.serving.sync import SyncStore, handle

log = structlog.get_logger("katalogi.serving_sync")


class PushMessage(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    data: str = ""
    message_id: str = Field("", alias="messageId")


class PushEnvelope(BaseModel):
    message: PushMessage
    subscription: str = ""


def create_app(settings: Settings | None = None, store: SyncStore | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if store is not None:  # injected (tests)
            app.state.store = store
            yield
            return
        mongo = MongoTitleRepository.from_settings(settings)
        app.state.store = mongo
        try:
            yield
        finally:
            mongo.close()

    app = FastAPI(title="Katalogi serving-sync", version=__version__, lifespan=lifespan)

    @app.post("/events/title-changed", status_code=204)
    def title_changed(envelope: PushEnvelope, request: Request) -> Response:
        message_id = envelope.message.message_id
        try:
            event = TitleChanged.model_validate_json(base64.b64decode(envelope.message.data))
        except ValueError as exc:  # bad base64 or JSON, or not a title-changed event
            log.error("event_unreadable", message_id=message_id, error=str(exc)[:500])
            return Response(status_code=204)
        outcome = handle(event, request.app.state.store)
        log.info(
            "event_handled",
            outcome=outcome,
            media=event.media,
            tmdb_id=event.tmdb_id,
            message_id=message_id,
        )
        return Response(status_code=204)

    return app
