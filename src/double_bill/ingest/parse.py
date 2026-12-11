from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Any

TOP_CAST = 10
TOP_PRODUCERS = 3
MIN_FEATURE_RUNTIME = 40
TV_MOVIE_GENRE_ID = 10770
UK_COUNTRY = "GB"
THEATRICAL_TYPE = 3
LIMITED_THEATRICAL_TYPE = 2

CORE_CREW_JOBS = frozenset(
    {
        "Director",
        "Writer",
        "Screenplay",
        "Producer",
        "Original Music Composer",
        "Director of Photography",
        "Editor",
    }
)


class SkipReason(StrEnum):
    """Why a fetched film is not stored. Only released feature films are kept."""

    NOT_RELEASED = "not_released"
    TV_MOVIE = "tv_movie"
    NO_RUNTIME = "no_runtime"
    SHORT = "short"


@dataclass(frozen=True)
class FilmRecord:
    tmdb_id: int
    imdb_id: str | None
    title: str
    original_title: str | None
    original_language: str | None
    release_date: date | None
    runtime: int | None
    overview: str | None
    tagline: str | None
    status: str | None
    adult: bool
    budget: int | None
    revenue: int | None
    popularity: float | None
    vote_average: float | None
    vote_count: int | None
    collection_id: int | None
    uk_release_date: date | None
    uk_certification: str | None
    poster_path: str | None
    backdrop_path: str | None


@dataclass(frozen=True)
class CollectionRecord:
    id: int
    name: str


@dataclass(frozen=True)
class NamedRecord:
    """A genre or keyword."""

    id: int
    name: str


@dataclass(frozen=True)
class PersonRecord:
    id: int
    name: str
    original_name: str | None
    gender: int | None
    known_for_department: str | None
    popularity: float | None
    profile_path: str | None


@dataclass(frozen=True)
class CastRecord:
    credit_id: str
    person_id: int
    character: str | None
    billing_order: int


@dataclass(frozen=True)
class CrewRecord:
    credit_id: str
    person_id: int
    department: str | None
    job: str


@dataclass(frozen=True)
class AlternativeTitleRecord:
    title: str
    country: str
    type: str


@dataclass(frozen=True)
class ParsedFilm:
    film: FilmRecord
    collection: CollectionRecord | None
    genres: list[NamedRecord]
    keywords: list[NamedRecord]
    people: list[PersonRecord]
    cast: list[CastRecord]
    crew: list[CrewRecord]
    alternative_titles: list[AlternativeTitleRecord]
    raw: dict[str, Any]


def _text(value: Any) -> str | None:
    """TMDB uses empty strings for missing text, so those become None."""
    return value if isinstance(value, str) and value.strip() else None


def _positive(value: Any) -> int | None:
    """TMDB uses 0 for an unknown budget, revenue or runtime."""
    return value if isinstance(value, int) and value > 0 else None


def _date(value: Any) -> date | None:
    text = _text(value)
    if text is None:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def skip_reason(
    payload: dict[str, Any], today: date | None = None
) -> SkipReason | None:
    """Return why a film should not be stored, or None for a released feature film.

    TMDB sometimes marks a film Released a few days before its release date, so
    a release date after `today` also counts as not released.
    """
    if payload.get("status") != "Released":
        return SkipReason.NOT_RELEASED
    release_date = _date(payload.get("release_date"))
    if release_date is not None and release_date > (today or date.today()):
        return SkipReason.NOT_RELEASED
    genre_ids = {genre.get("id") for genre in payload.get("genres") or []}
    if TV_MOVIE_GENRE_ID in genre_ids:
        return SkipReason.TV_MOVIE
    runtime = _positive(payload.get("runtime"))
    if runtime is None:
        return SkipReason.NO_RUNTIME
    if runtime < MIN_FEATURE_RUNTIME:
        return SkipReason.SHORT
    return None


def _uk_releases(payload: dict[str, Any]) -> list[dict[str, Any]]:
    results = (payload.get("release_dates") or {}).get("results") or []
    for country in results:
        if country.get("iso_3166_1") == UK_COUNTRY:
            return country.get("release_dates") or []
    return []


def uk_release(payload: dict[str, Any]) -> tuple[date | None, str | None]:
    """Earliest UK theatrical release (else limited) and its certification."""
    releases = [
        (_date(entry.get("release_date")), _text(entry.get("certification")), entry)
        for entry in _uk_releases(payload)
    ]
    releases = [r for r in releases if r[0] is not None]
    for release_type in (THEATRICAL_TYPE, LIMITED_THEATRICAL_TYPE):
        matching = sorted(
            (r for r in releases if r[2].get("type") == release_type),
            key=lambda r: r[0],
        )
        if matching:
            release_date, certification, _ = matching[0]
            if certification is None:
                certification = next((r[1] for r in releases if r[1]), None)
            return release_date, certification
    return None, next((r[1] for r in releases if r[1]), None)


def trim_raw_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """The payload to store, with release dates reduced to the UK entry."""
    trimmed = dict(payload)
    results = (payload.get("release_dates") or {}).get("results") or []
    trimmed["release_dates"] = {
        "results": [r for r in results if r.get("iso_3166_1") == UK_COUNTRY]
    }
    return trimmed


def _person(credit: dict[str, Any]) -> PersonRecord:
    gender = credit.get("gender")
    return PersonRecord(
        id=credit["id"],
        name=credit.get("name") or "",
        original_name=_text(credit.get("original_name")),
        gender=gender if isinstance(gender, int) else None,
        known_for_department=_text(credit.get("known_for_department")),
        popularity=credit.get("popularity"),
        profile_path=_text(credit.get("profile_path")),
    )


def _parse_cast(credits: dict[str, Any]) -> list[dict[str, Any]]:
    """The top-billed cast, keeping only the first credit if a person repeats."""
    ordered = sorted(
        (c for c in credits.get("cast") or [] if c.get("id") and c.get("credit_id")),
        key=lambda c: c.get("order", 0),
    )
    seen: set[int] = set()
    kept = []
    for credit in ordered:
        if credit["id"] in seen:
            continue
        seen.add(credit["id"])
        kept.append(credit)
        if len(kept) == TOP_CAST:
            break
    return kept


def _parse_crew(credits: dict[str, Any]) -> list[dict[str, Any]]:
    """Core crew jobs only, with the number of producers capped."""
    kept = []
    seen_credits: set[str] = set()
    producers = 0
    for credit in credits.get("crew") or []:
        job = credit.get("job")
        if not credit.get("id") or not credit.get("credit_id") or not job:
            continue
        if job not in CORE_CREW_JOBS or credit["credit_id"] in seen_credits:
            continue
        if job == "Producer":
            producers += 1
            if producers > TOP_PRODUCERS:
                continue
        seen_credits.add(credit["credit_id"])
        kept.append(credit)
    return kept


def _parse_alternative_titles(payload: dict[str, Any]) -> list[AlternativeTitleRecord]:
    titles = (payload.get("alternative_titles") or {}).get("titles") or []
    seen: set[tuple[str, str]] = set()
    records = []
    for entry in titles:
        title = _text(entry.get("title"))
        country = entry.get("iso_3166_1") or ""
        if title is None or (title, country) in seen:
            continue
        seen.add((title, country))
        records.append(
            AlternativeTitleRecord(
                title=title, country=country, type=entry.get("type") or ""
            )
        )
    return records


def parse_film(payload: dict[str, Any]) -> ParsedFilm:
    """Turn a TMDB movie response into plain records, with no database access."""
    collection_data = payload.get("belongs_to_collection")
    collection = (
        CollectionRecord(id=collection_data["id"], name=collection_data["name"])
        if collection_data
        else None
    )
    uk_date, uk_certification = uk_release(payload)
    film = FilmRecord(
        tmdb_id=payload["id"],
        imdb_id=_text(payload.get("imdb_id")),
        title=payload.get("title") or "",
        original_title=_text(payload.get("original_title")),
        original_language=_text(payload.get("original_language")),
        release_date=_date(payload.get("release_date")),
        runtime=_positive(payload.get("runtime")),
        overview=_text(payload.get("overview")),
        tagline=_text(payload.get("tagline")),
        status=_text(payload.get("status")),
        adult=bool(payload.get("adult")),
        budget=_positive(payload.get("budget")),
        revenue=_positive(payload.get("revenue")),
        popularity=payload.get("popularity"),
        vote_average=payload.get("vote_average"),
        vote_count=payload.get("vote_count"),
        collection_id=collection.id if collection else None,
        uk_release_date=uk_date,
        uk_certification=uk_certification,
        poster_path=_text(payload.get("poster_path")),
        backdrop_path=_text(payload.get("backdrop_path")),
    )

    credits = payload.get("credits") or {}
    cast_credits = _parse_cast(credits)
    crew_credits = _parse_crew(credits)

    people: dict[int, PersonRecord] = {}
    for credit in cast_credits + crew_credits:
        people.setdefault(credit["id"], _person(credit))

    return ParsedFilm(
        film=film,
        collection=collection,
        genres=[
            NamedRecord(id=g["id"], name=g["name"]) for g in payload.get("genres") or []
        ],
        keywords=[
            NamedRecord(id=k["id"], name=k["name"])
            for k in (payload.get("keywords") or {}).get("keywords") or []
        ],
        people=list(people.values()),
        cast=[
            CastRecord(
                credit_id=c["credit_id"],
                person_id=c["id"],
                character=_text(c.get("character")),
                billing_order=c.get("order", 0),
            )
            for c in cast_credits
        ],
        crew=[
            CrewRecord(
                credit_id=c["credit_id"],
                person_id=c["id"],
                department=_text(c.get("department")),
                job=c["job"],
            )
            for c in crew_credits
        ],
        alternative_titles=_parse_alternative_titles(payload),
        raw=trim_raw_payload(payload),
    )
