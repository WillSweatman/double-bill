from dataclasses import asdict
from datetime import datetime

from django.db import transaction
from django.utils import timezone

from double_bill.catalogue.models import (
    AlternativeTitle,
    Cast,
    Collection,
    Crew,
    Film,
    Genre,
    Keyword,
    Person,
    RawResponse,
)
from double_bill.ingest.parse import NamedRecord, ParsedFilm, PersonRecord

PERSON_FIELDS = [
    "name",
    "original_name",
    "gender",
    "known_for_department",
    "popularity",
    "profile_path",
]


def _upsert_named(model: type[Genre] | type[Keyword], records: list[NamedRecord]):
    model.objects.bulk_create(
        [model(id=r.id, name=r.name) for r in records],
        update_conflicts=True,
        unique_fields=["id"],
        update_fields=["name"],
    )


def _upsert_people(records: list[PersonRecord]):
    Person.objects.bulk_create(
        [Person(**asdict(r)) for r in records],
        update_conflicts=True,
        unique_fields=["id"],
        update_fields=PERSON_FIELDS,
    )


def store_film(parsed: ParsedFilm, fetched_at: datetime | None = None) -> Film:
    """Write one parsed film in a single transaction.

    Safe to repeat: shared rows (people, genres, keywords, the collection) are
    updated in place, and the film's own credits and titles are replaced, so a
    reload never leaves duplicates or stale rows.
    """
    fetched_at = fetched_at or timezone.now()
    with transaction.atomic():
        if parsed.collection:
            Collection.objects.update_or_create(
                id=parsed.collection.id, defaults={"name": parsed.collection.name}
            )
        _upsert_named(Genre, parsed.genres)
        _upsert_named(Keyword, parsed.keywords)
        _upsert_people(parsed.people)

        values = asdict(parsed.film)
        tmdb_id = values.pop("tmdb_id")
        film, _ = Film.objects.update_or_create(
            tmdb_id=tmdb_id, defaults={**values, "fetched_at": fetched_at}
        )
        RawResponse.objects.update_or_create(
            film=film, defaults={"payload": parsed.raw, "fetched_at": fetched_at}
        )

        film.genres.set([g.id for g in parsed.genres])
        film.keywords.set([k.id for k in parsed.keywords])

        Cast.objects.filter(film=film).delete()
        Cast.objects.bulk_create(
            [Cast(film=film, **asdict(c)) for c in parsed.cast]
        )
        Crew.objects.filter(film=film).delete()
        Crew.objects.bulk_create(
            [Crew(film=film, **asdict(c)) for c in parsed.crew]
        )
        AlternativeTitle.objects.filter(film=film).delete()
        titles = parsed.alternative_titles
        AlternativeTitle.objects.bulk_create(
            [AlternativeTitle(film=film, **asdict(t)) for t in titles]
        )
    return film
