import re
from typing import Annotated, Any, Literal

import structlog
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from katalogi.api.deps import Repo
from katalogi.api.errors import ErrorResponse
from katalogi.api.health import MongoCheck
from katalogi.api.pagination import TitlePage, fetch_page
from katalogi.models import (
    KATALOGI_ID_PATTERN,
    AvailabilityType,
    GoldenTitle,
    ProviderCount,
    TitleType,
)
from katalogi.serving.mongo import ExternalSource, TitleFilter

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
    str, PathParam(pattern=KATALOGI_ID_PATTERN, examples=["kt_3a1f0c9e8b7d6a52"])
]
Limit = Annotated[int, Query(ge=1, le=100, description="Titles per page.")]
Cursor = Annotated[
    str | None, Query(max_length=200, description="`next_cursor` from the previous page.")
]
Year = Annotated[int | None, Query(ge=1870, le=2100)]
Region = Annotated[
    Literal["FI"], Query(description="Only FI: Katalogi keeps Finnish availability only.")
]


class HealthResponse(BaseModel):
    status: Literal["ok", "unavailable"]
    checks: dict[str, Literal["ok", "unreachable"]]


health_router = APIRouter(tags=["ops"])
titles_router = APIRouter(prefix="/titles", tags=["titles"], responses=ERRORS)
availability_router = APIRouter(prefix="/availability", tags=["availability"], responses=ERRORS)


@health_router.get(
    "/health",
    response_model=HealthResponse,
    responses={503: {"model": HealthResponse, "description": "A dependency is down"}},
)
def health(request: Request, repo: Repo) -> HealthResponse | JSONResponse:
    """Liveness plus a MongoDB check, at most one ping per 10 s per instance. No API key needed."""
    mongo_check: MongoCheck = request.app.state.mongo_check
    if not mongo_check.ok(repo):
        body = HealthResponse(status="unavailable", checks={"mongodb": "unreachable"})
        return JSONResponse(body.model_dump(), status_code=503)
    return HealthResponse(status="ok", checks={"mongodb": "ok"})


@titles_router.get("", response_model=TitlePage)
def list_titles(
    repo: Repo,
    q: Annotated[
        str | None,
        Query(min_length=1, max_length=100, description="Words that must all be in a title."),
    ] = None,
    title_type: Annotated[TitleType | None, Query(alias="type")] = None,
    year_from: Year = None,
    year_to: Year = None,
    genre: Annotated[str | None, Query(max_length=50, examples=["Drama"])] = None,
    limit: Limit = 20,
    cursor: Cursor = None,
) -> TitlePage:
    """Titles matching every filter given, most IMDb votes first.

    `q` searches the original, English and Finnish titles, ignoring case and accents. `genre`
    is an IMDb genre name (`Drama`, `Sci-Fi`, ...).
    """
    if year_from is not None and year_to is not None and year_from > year_to:
        raise HTTPException(422, "year_from must not be after year_to")
    title_filter = TitleFilter(
        q=q, type=title_type, year_from=year_from, year_to=year_to, genre=genre
    )
    return fetch_page(repo, title_filter, cursor, limit)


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


@availability_router.get("", response_model=TitlePage)
def titles_on_provider(
    repo: Repo,
    region: Region = "FI",
    provider: Annotated[
        str | None,
        Query(
            max_length=100,
            examples=["Netflix"],
            description="Exact name, as `/availability/providers` lists it. Omit for any.",
        ),
    ] = None,
    availability_type: Annotated[
        AvailabilityType | None,
        Query(alias="type", description="Included in a subscription, for rent, or for sale."),
    ] = None,
    limit: Limit = 20,
    cursor: Cursor = None,
) -> TitlePage:
    """Titles available in Finland, on one provider or any, most IMDb votes first."""
    title_filter = TitleFilter(provider=provider, availability=availability_type, available=True)
    return fetch_page(repo, title_filter, cursor, limit)


@availability_router.get("/providers", response_model=list[ProviderCount])
def list_providers(repo: Repo, region: Region = "FI") -> list[ProviderCount]:
    """Every provider with titles in Finland, and how many, most first."""
    return repo.providers()
