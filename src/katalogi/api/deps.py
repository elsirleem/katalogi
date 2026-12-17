"""Request-scoped dependencies: the repository, API-key auth and request-id middleware."""

import re
import secrets
import time
import uuid
from typing import Annotated

import structlog
from fastapi import Depends, HTTPException, Request, Response, Security
from fastapi.security import APIKeyHeader
from starlette.middleware.base import RequestResponseEndpoint

from katalogi.config import Settings
from katalogi.serving.mongo import TitleRepository

log = structlog.get_logger("katalogi.api")

_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)
# Accept a caller's request id only if it's short and plain, so it can't inject into logs.
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def get_repository(request: Request) -> TitleRepository:
    repository: TitleRepository = request.app.state.repository
    return repository


Repo = Annotated[TitleRepository, Depends(get_repository)]


def require_api_key(
    request: Request, api_key: Annotated[str | None, Security(_api_key_header)]
) -> None:
    settings: Settings = request.app.state.settings
    expected = settings.api_key.get_secret_value().encode()
    if not api_key or not secrets.compare_digest(api_key.encode(), expected):
        raise HTTPException(
            status_code=401,
            detail="Missing or invalid API key (send it in the X-API-Key header)",
            headers={"WWW-Authenticate": "ApiKey"},
        )


async def request_context(request: Request, call_next: RequestResponseEndpoint) -> Response:
    incoming = request.headers.get("X-Request-ID", "")
    request_id = incoming if _SAFE_REQUEST_ID.match(incoming) else uuid.uuid4().hex
    request.state.request_id = request_id
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id=request_id)

    start = time.perf_counter()
    response = await call_next(request)
    duration_ms = round((time.perf_counter() - start) * 1000, 1)
    response.headers["X-Request-ID"] = request_id
    # Time spent in the app, so a client can tell it apart from the network (latency checks).
    response.headers["Server-Timing"] = f"app;dur={duration_ms}"
    log.info(
        "request",
        method=request.method,
        path=request.url.path,
        status=response.status_code,
        duration_ms=duration_ms,
    )
    return response
