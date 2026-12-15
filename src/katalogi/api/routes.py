import re
from typing import Annotated, Any, Literal

import structlog
from fastapi import APIRouter, HTTPException
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from katalogi.api.deps import Repo
from katalogi.api.errors import ErrorResponse
from katalogi.models import GoldenTitle
from katalogi.serving.mongo import ExternalSource

log = structlog.get_logger(__name__)

ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse, "description": "Missing or invalid API key"},
    404: {"model": ErrorResponse, "description": "No such title"},
    422: {"model": ErrorResponse, "description": "Malformed id"},
}

EXTERNAL_ID_FORMATS: dict[ExternalSource, re.Pattern[str]] = {
    "imdb": re.compile(r"^tt\d{7,10}$"),
    "wikidata": re.compile(r"^Q\d{1,12}$"),
    "tmdb_movie": re.compile(r"^\d{1,10}$"),
    "tmdb_tv": re.compile(r"^\d{1,10}$"),
}

KatalogiId = Annotated[
    str, PathParam(pattern=r"^kt_[0-9a-f]{16}$", examples=["kt_3a1f0c9e8b7d6a52"])
]


class HealthResponse(BaseModel):
    status: Literal["ok", "unavailable"]
    checks: dict[str, Literal["ok", "unreachable"]]


health_router = APIRouter(tags=["ops"])
titles_router = APIRouter(prefix="/titles", tags=["titles"], responses=ERRORS)


@health_router.get(
    "/health",
    response_model=HealthResponse,
    responses={503: {"model": HealthResponse, "description": "A dependency is down"}},
)
def health(repo: Repo) -> HealthResponse | JSONResponse:
    """Liveness plus a MongoDB ping. No API key needed."""
    try:
        repo.ping()
    except Exception as exc:
        log.warning("health_check_failed", dependency="mongodb", error=str(exc))
        body = HealthResponse(status="unavailable", checks={"mongodb": "unreachable"})
        return JSONResponse(body.model_dump(), status_code=503)
    return HealthResponse(status="ok", checks={"mongodb": "ok"})


@titles_router.get("/by-external/{source}/{external_id}", response_model=GoldenTitle)
def get_title_by_external_id(
    source: ExternalSource,
    external_id: Annotated[str, PathParam(examples=["tt0111161"])],
    repo: Repo,
) -> GoldenTitle:
    """Look a title up by its IMDb id (`tt…`), Wikidata id (`Q…`) or TMDB movie/TV id."""
    if not EXTERNAL_ID_FORMATS[source].match(external_id):
        raise HTTPException(422, f"'{external_id}' is not a valid {source} id")
    title = repo.get_by_external(source, external_id)
    if title is None:
        raise HTTPException(404, f"No title with {source} id {external_id}")
    return title


@titles_router.get("/{katalogi_id}", response_model=GoldenTitle)
def get_title(katalogi_id: KatalogiId, repo: Repo) -> GoldenTitle:
    """The full golden record for one title."""
    title = repo.get(katalogi_id)
    if title is None:
        raise HTTPException(404, f"No title with id {katalogi_id}")
    return title
