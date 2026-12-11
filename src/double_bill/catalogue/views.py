from django.shortcuts import get_object_or_404, render

from double_bill.catalogue.models import Film
from double_bill.catalogue.search import (
    SORTS,
    award_choices,
    genre_choices,
    parse_filters,
    search_films,
    year_bounds,
)

CREW_ORDER = [
    "Director",
    "Writer",
    "Screenplay",
    "Producer",
    "Original Music Composer",
    "Director of Photography",
    "Editor",
]


def search(request):
    filters = parse_filters(request.GET)
    page = search_films(filters)
    low, high = year_bounds()

    # Page links keep the current filters but drop the page and partial flags.
    query = request.GET.copy()
    query.pop("page", None)
    query.pop("partial", None)

    context = {
        "filters": filters,
        "page": page,
        "films": page.object_list,
        "total": page.paginator.count,
        "genres": genre_choices(),
        "awards": award_choices(),
        "selected_genres": set(filters.genres),
        "year_low": low,
        "year_high": high,
        "year_min": min(max(filters.year_min or low, low), high),
        "year_max": max(min(filters.year_max or high, high), low),
        "sorts": [(key, label) for key, (label, _) in SORTS.items()],
        "query_string": query.urlencode(),
    }
    template = (
        "catalogue/_results.html"
        if request.GET.get("partial")
        else "catalogue/search.html"
    )
    return render(request, template, context)


def film_detail(request, tmdb_id: int):
    film = get_object_or_404(Film.objects.select_related("collection"), pk=tmdb_id)

    crew_by_job: dict[str, list[str]] = {}
    for credit in film.crew.select_related("person").order_by("job", "person__name"):
        names = crew_by_job.setdefault(credit.job, [])
        if credit.person.name not in names:
            names.append(credit.person.name)
    crew = [(job, crew_by_job[job]) for job in CREW_ORDER if job in crew_by_job]

    context = {
        "film": film,
        "genres": film.genres.order_by("name"),
        "keywords": film.keywords.order_by("name"),
        "cast": film.cast.select_related("person").order_by("billing_order"),
        "crew": crew,
        "alternative_titles": film.alternative_titles.order_by("country", "title"),
        "same_collection": (
            Film.objects.filter(collection=film.collection)
            .exclude(pk=film.pk)
            .order_by("release_date")
            if film.collection
            else []
        ),
        "nominations": film.oscar_nominations.order_by("-won", "category"),
    }
    return render(request, "catalogue/film.html", context)
