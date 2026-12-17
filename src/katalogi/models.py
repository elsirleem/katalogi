"""The golden record: one merged title, as stored in MongoDB and returned by the API."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

TitleType = Literal["movie", "series"]
MatchMethod = Literal["tmdb_external_id", "wikidata_id", "fuzzy"]
SourceName = Literal["imdb", "tmdb", "wikidata"]
AvailabilityType = Literal["flatrate", "rent", "buy"]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True)


class ExternalIds(_Model):
    imdb: str | None = Field(None, examples=["tt0111161"])
    tmdb: int | None = Field(None, description="TMDB movie id or TV id, depending on `type`.")
    wikidata: str | None = Field(None, examples=["Q172241"])


class TitleNames(_Model):
    original: str
    en: str | None = None
    fi: str | None = None


class Overview(_Model):
    en: str | None = None
    fi: str | None = None
    fi_ai_generated: bool = False


class Person(_Model):
    name: str
    tmdb_id: int | None = None


class CastMember(Person):
    character: str | None = None


class People(_Model):
    directors: list[Person] = Field(default_factory=list)
    top_cast: list[CastMember] = Field(default_factory=list)


class Rating(_Model):
    score: float
    votes: int


class Ratings(_Model):
    """Kept per source on purpose: the scales and audiences differ, so they are never merged."""

    imdb: Rating | None = None
    tmdb: Rating | None = None


class Availability(_Model):
    provider: str
    type: AvailabilityType


class MatchInfo(_Model):
    method: MatchMethod
    confidence: float = Field(ge=0, le=1)


class Lineage(_Model):
    sources: list[SourceName]
    updated_at: datetime
    ai_generator: str | None = Field(
        None,
        description="What wrote `overview.fi` when it's AI-made, with its version.",
        examples=["cloud-translation-v3/nmt@1"],
    )


KATALOGI_ID_PATTERN = r"^kt_[0-9a-f]{16}$"


class GoldenTitle(_Model):
    katalogi_id: str = Field(pattern=KATALOGI_ID_PATTERN, examples=["kt_3a1f0c9e8b7d6a52"])
    type: TitleType
    ids: ExternalIds
    title: TitleNames
    year: int | None = None
    runtime_min: int | None = None
    genres: list[str] = Field(default_factory=list)
    countries: list[str] = Field(default_factory=list, description="ISO 3166-1 alpha-2 codes.")
    overview: Overview = Field(default_factory=Overview)
    people: People = Field(default_factory=People)
    ratings: Ratings = Field(default_factory=Ratings)
    availability_fi: list[Availability] = Field(default_factory=list)
    match: MatchInfo
    lineage: Lineage


class TitleSummary(_Model):
    """A title in a list: enough to show and filter it. `GET /titles/{katalogi_id}` has the rest."""

    katalogi_id: str = Field(pattern=KATALOGI_ID_PATTERN, examples=["kt_3a1f0c9e8b7d6a52"])
    type: TitleType
    ids: ExternalIds
    title: TitleNames
    year: int | None = None
    runtime_min: int | None = None
    genres: list[str] = Field(default_factory=list)
    ratings: Ratings = Field(default_factory=Ratings)
    availability_fi: list[Availability] = Field(default_factory=list)


class ProviderCount(_Model):
    provider: str = Field(examples=["Netflix"])
    titles: int = Field(description="Titles available on this provider in any way.")


class ScoredTitle(TitleSummary):
    score: float = Field(description="Cosine similarity of the embeddings: 1 is identical.")


class SimilarTitles(_Model):
    katalogi_id: str
    items: list[ScoredTitle]


class SearchResults(_Model):
    query: str
    items: list[ScoredTitle]
