from dataclasses import dataclass
from datetime import date

from django.core.paginator import Page, Paginator
from django.db.models import Count, F, Max, Min, Prefetch, Q, QuerySet
from django.http import QueryDict

from double_bill.catalogue.models import (
    AlternativeTitle,
    Cast,
    Crew,
    Film,
    Genre,
    OscarNomination,
)

PAGE_SIZE = 24
MAX_TERMS = 6
# A rating from very few votes means little, so the minimum-rating filter
# only counts films with at least this many.
MIN_VOTES_FOR_RATING = 20
CARD_CAST = 4
ENGLISH = "en"
ANY_AWARD = "any"
AWARD_CATEGORIES = {c.value: c.label for c in OscarNomination.Category}

SORTS = {
    "popularity": ("Most popular", ("-popularity",)),
    "rating": ("Highest rated", ("-vote_average", "-vote_count")),
    "newest": ("Newest first", ("-release_date",)),
    "oldest": ("Oldest first", ("release_date",)),
    "title": ("Title A to Z", ("title",)),
}
DEFAULT_SORT = "popularity"


@dataclass(frozen=True)
class Filters:
    q: str = ""
    genres: tuple[int, ...] = ()
    year_min: int | None = None
    year_max: int | None = None
    min_rating: float = 0.0
    sort: str = DEFAULT_SORT
    page: int = 1
    english_only: bool = False
    award: str = ""
    won_only: bool = False


def _int(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def _float(value: str | None) -> float:
    try:
        return max(0.0, min(10.0, float(value))) if value is not None else 0.0
    except ValueError:
        return 0.0


def _flag(value: str | None) -> bool:
    return (value or "").lower() in {"1", "on", "true"}


def parse_filters(params: QueryDict) -> Filters:
    """Read the filters from a query string, ignoring anything malformed."""
    genres = tuple(g for g in (_int(v) for v in params.getlist("genre")) if g)
    sort = params.get("sort", DEFAULT_SORT)
    award = params.get("award", "")
    return Filters(
        q=params.get("q", "").strip()[:100],
        genres=genres,
        year_min=_int(params.get("year_min")),
        year_max=_int(params.get("year_max")),
        min_rating=_float(params.get("min_rating")),
        sort=sort if sort in SORTS else DEFAULT_SORT,
        page=max(1, _int(params.get("page")) or 1),
        english_only=_flag(params.get("english")),
        award=award if award == ANY_AWARD or award in AWARD_CATEGORIES else "",
        won_only=_flag(params.get("won")),
    )


def year_bounds() -> tuple[int, int]:
    """The earliest and latest release years in the database."""
    bounds = Film.objects.aggregate(first=Min("release_date"), last=Max("release_date"))
    first, last = bounds["first"], bounds["last"]
    return (first.year if first else 1900, last.year if last else date.today().year)


def _text_filter(term: str) -> Q:
    """A film matches a word found in a title, a cast or crew name, or a keyword."""
    return (
        Q(title__icontains=term)
        | Q(original_title__icontains=term)
        | Q(
            pk__in=AlternativeTitle.objects.filter(title__icontains=term).values(
                "film_id"
            )
        )
        | Q(pk__in=Cast.objects.filter(person__name__icontains=term).values("film_id"))
        | Q(pk__in=Crew.objects.filter(person__name__icontains=term).values("film_id"))
        | Q(
            pk__in=Film.keywords.through.objects.filter(
                keyword__name__icontains=term
            ).values("film_id")
        )
    )


def _ordering(sort: str) -> list:
    fields = [
        F(name[1:]).desc(nulls_last=True)
        if name.startswith("-")
        else F(name).asc(nulls_last=True)
        for name in SORTS[sort][1]
    ]
    return [*fields, "tmdb_id"]


def build_queryset(filters: Filters) -> QuerySet[Film]:
    films = Film.objects.all()
    # Every word must match somewhere, so "keanu matrix" finds the film by its
    # actor and its title together.
    for term in filters.q.split()[:MAX_TERMS]:
        films = films.filter(_text_filter(term))
    for genre_id in filters.genres:
        films = films.filter(genres__id=genre_id)
    if filters.english_only:
        # The language the film was made in, as TMDB records it.
        films = films.filter(original_language=ENGLISH)
    if filters.award or filters.won_only:
        # "Winners only" with no award chosen means winners of any Oscar.
        nominations = OscarNomination.objects.all()
        if filters.award in AWARD_CATEGORIES:
            nominations = nominations.filter(category=filters.award)
        if filters.won_only:
            nominations = nominations.filter(won=True)
        films = films.filter(pk__in=nominations.values("film_id"))

    low, high = year_bounds()
    # Leave films with no release date alone unless the range is narrowed.
    if filters.year_min is not None and filters.year_min > low:
        films = films.filter(release_date__gte=date(filters.year_min, 1, 1))
    if filters.year_max is not None and filters.year_max < high:
        films = films.filter(release_date__lte=date(filters.year_max, 12, 31))
    if filters.min_rating > 0:
        films = films.filter(
            vote_average__gte=filters.min_rating, vote_count__gte=MIN_VOTES_FOR_RATING
        )
    return films.order_by(*_ordering(filters.sort))


def search_films(filters: Filters) -> Page:
    """One page of matching films, with what the result cards need preloaded."""
    films = build_queryset(filters).prefetch_related(
        "genres",
        Prefetch(
            "cast",
            queryset=Cast.objects.select_related("person").order_by("billing_order"),
        ),
        Prefetch(
            "crew",
            queryset=Crew.objects.select_related("person").filter(job="Director"),
            to_attr="directors",
        ),
    )
    page = Paginator(films, PAGE_SIZE).get_page(filters.page)
    _attach_oscar_counts(page.object_list)
    return page


def _attach_oscar_counts(films) -> None:
    """Give each film on the page its Oscar win and nomination counts."""
    films = list(films)
    counts = {
        row["film_id"]: row
        for row in OscarNomination.objects.filter(film_id__in=[f.pk for f in films])
        .values("film_id")
        .annotate(total=Count("id"), wins=Count("id", filter=Q(won=True)))
    }
    for film in films:
        row = counts.get(film.pk)
        film.oscar_noms = row["total"] if row else 0
        film.oscar_wins = row["wins"] if row else 0


def genre_choices() -> list[Genre]:
    return list(Genre.objects.filter(films__isnull=False).distinct().order_by("name"))


def award_choices() -> list[tuple[str, str]]:
    """The award options: all films, any Oscar, then each category we have saved."""
    saved = set(OscarNomination.objects.values_list("category", flat=True).distinct())
    if not saved:
        return []
    return [
        ("", "All films"),
        (ANY_AWARD, "Any Oscar"),
        *[(v, label) for v, label in AWARD_CATEGORIES.items() if v in saved],
    ]

