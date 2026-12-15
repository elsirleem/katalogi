"""Typed views of the raw source rows: what matching and merging work from."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from katalogi.models import Availability, AvailabilityType, CastMember, Person, TitleType
from katalogi.sources.tmdb import MediaType

TOP_CAST = 10
AVAILABILITY_TYPES: tuple[AvailabilityType, ...] = ("flatrate", "rent", "buy")
IMDB_TITLE_TYPES: dict[str, TitleType] = {
    "movie": "movie",
    "tvSeries": "series",
    "tvMiniSeries": "series",
}
MEDIA_TO_TYPE: dict[MediaType, TitleType] = {"movie": "movie", "tv": "series"}


@dataclass(frozen=True)
class ImdbTitle:
    imdb_id: str
    type: TitleType
    primary_title: str
    original_title: str | None = None
    year: int | None = None
    runtime_min: int | None = None
    genres: tuple[str, ...] = ()
    rating: float | None = None
    votes: int | None = None
    title_fi: str | None = None


@dataclass(frozen=True)
class TmdbTitle:
    media: MediaType
    tmdb_id: int
    imdb_id: str | None = None
    original_title: str | None = None
    title_en: str | None = None
    title_fi: str | None = None
    overview_en: str | None = None
    overview_fi: str | None = None
    year: int | None = None
    runtime_min: int | None = None
    genres: tuple[str, ...] = ()
    origin_countries: tuple[str, ...] = ()
    directors: tuple[Person, ...] = ()
    top_cast: tuple[CastMember, ...] = ()
    rating: float | None = None
    votes: int | None = None
    availability_fi: tuple[Availability, ...] = field(default_factory=tuple)

    @property
    def type(self) -> TitleType:
        return MEDIA_TO_TYPE[self.media]

    @property
    def ref(self) -> str:
        return f"{self.media}:{self.tmdb_id}"


def imdb_title_from_row(row: Mapping[str, Any], title_fi: str | None = None) -> ImdbTitle | None:
    title_type = IMDB_TITLE_TYPES.get(row["title_type"])
    if title_type is None:
        return None
    rating = row.get("average_rating")
    return ImdbTitle(
        imdb_id=row["tconst"],
        type=title_type,
        primary_title=row["primary_title"],
        original_title=row.get("original_title"),
        year=row.get("start_year"),
        runtime_min=row.get("runtime_minutes"),
        genres=tuple(g for g in (row.get("genres") or "").split(",") if g),
        rating=float(rating) if rating is not None else None,
        votes=row.get("num_votes"),
        title_fi=title_fi,
    )


def pick_finnish_aka(akas: Iterable[Mapping[str, Any]]) -> str | None:
    """IMDb's display title for Finland if there is one, else the first listed."""
    ranked = sorted(
        akas, key=lambda a: ("imdbDisplay" not in (a.get("types") or ""), a["ordering"])
    )
    return ranked[0]["title"] if ranked else None


def parse_tmdb(media: MediaType, payload: Mapping[str, Any]) -> TmdbTitle:
    is_movie = media == "movie"
    finnish = _translation(payload, "fi")
    credits = payload.get("credits") or {}

    if is_movie:
        directors = tuple(
            Person(name=c["name"], tmdb_id=c.get("id"))
            for c in credits.get("crew", [])
            if c.get("job") == "Director"
        )
        runtime = payload.get("runtime") or None
    else:  # series: the creators play the director's role
        directors = tuple(
            Person(name=c["name"], tmdb_id=c.get("id")) for c in payload.get("created_by", [])
        )
        runtime = next(iter(payload.get("episode_run_time") or []), None)

    cast = sorted(credits.get("cast", []), key=lambda c: c.get("order", 1_000_000))[:TOP_CAST]
    votes = payload.get("vote_count") or 0

    return TmdbTitle(
        media=media,
        tmdb_id=int(payload["id"]),
        imdb_id=(payload.get("external_ids") or {}).get("imdb_id") or None,
        original_title=_text(payload.get("original_title" if is_movie else "original_name")),
        title_en=_text(payload.get("title" if is_movie else "name")),
        title_fi=_text(finnish.get("title" if is_movie else "name")),
        overview_en=_text(payload.get("overview")),
        overview_fi=_text(finnish.get("overview")),
        year=_year(payload.get("release_date" if is_movie else "first_air_date")),
        runtime_min=runtime,
        genres=tuple(g["name"] for g in payload.get("genres", [])),
        origin_countries=tuple(payload.get("origin_country") or ()),
        directors=directors,
        top_cast=tuple(
            CastMember(name=c["name"], character=_text(c.get("character")), tmdb_id=c.get("id"))
            for c in cast
        ),
        rating=float(payload["vote_average"]) if votes else None,
        votes=votes or None,
        availability_fi=_availability(payload, "FI"),
    )


def _translation(payload: Mapping[str, Any], language: str) -> Mapping[str, Any]:
    """Translated fields for a language, preferring its home country (fi-FI over fi-XX)."""
    options = [
        t
        for t in (payload.get("translations") or {}).get("translations", [])
        if t.get("iso_639_1") == language
    ]
    options.sort(key=lambda t: t.get("iso_3166_1") != language.upper())
    return (options[0].get("data") or {}) if options else {}


def _availability(payload: Mapping[str, Any], region: str) -> tuple[Availability, ...]:
    offers = ((payload.get("watch/providers") or {}).get("results") or {}).get(region) or {}
    return tuple(
        Availability(provider=p["provider_name"], type=kind)
        for kind in AVAILABILITY_TYPES
        for p in offers.get(kind, [])
    )


def _text(value: Any) -> str | None:
    """TMDB uses "" for missing text; treat it as missing."""
    return (value.strip() or None) if isinstance(value, str) else None


def _year(value: Any) -> int | None:
    return int(value[:4]) if isinstance(value, str) and value[:4].isdigit() else None
