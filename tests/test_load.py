import copy
from datetime import UTC, date, datetime

import pytest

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
from double_bill.ingest.load import store_film
from double_bill.ingest.parse import parse_film
from tests.builders import cast_credit, crew_credit, load, make_payload

pytestmark = pytest.mark.django_db


def counts() -> dict[str, int]:
    return {
        "films": Film.objects.count(),
        "raw": RawResponse.objects.count(),
        "genres": Genre.objects.count(),
        "keywords": Keyword.objects.count(),
        "people": Person.objects.count(),
        "cast": Cast.objects.count(),
        "crew": Crew.objects.count(),
        "titles": AlternativeTitle.objects.count(),
        "collections": Collection.objects.count(),
        "film_genres": Film.genres.through.objects.count(),
        "film_keywords": Film.keywords.through.objects.count(),
    }


def store(payload: dict, **kwargs) -> Film:
    return store_film(parse_film(payload), **kwargs)


class TestStoringTheMatrix:
    def test_stores_every_part_of_the_film(self):
        film = store(load("the_matrix"))

        assert film.tmdb_id == 603
        assert counts() == {
            "films": 1,
            "raw": 1,
            "genres": 2,
            "keywords": 19,
            "people": 16,
            "cast": 10,
            "crew": 8,
            "titles": 11,
            "collections": 1,
            "film_genres": 2,
            "film_keywords": 19,
        }

    def test_film_fields(self):
        store(load("the_matrix"))

        film = Film.objects.get(tmdb_id=603)
        assert film.title == "The Matrix"
        assert film.release_date == date(1999, 3, 31)
        assert film.uk_release_date == date(1999, 6, 11)
        assert film.uk_certification == "15"
        assert film.collection.name == "The Matrix Collection"
        assert sorted(g.name for g in film.genres.all()) == [
            "Action",
            "Science Fiction",
        ]

    def test_relations_read_back(self):
        store(load("the_matrix"))
        film = Film.objects.get(tmdb_id=603)

        assert film.cast.order_by("billing_order").first().person.name == "Keanu Reeves"
        directors = film.crew.filter(job="Director").values_list(
            "person__name", flat=True
        )
        assert sorted(directors) == ["Lana Wachowski", "Lilly Wachowski"]

    def test_raw_response_holds_only_the_uk_release_dates(self):
        store(load("the_matrix"))

        payload = RawResponse.objects.get(film_id=603).payload
        assert [r["iso_3166_1"] for r in payload["release_dates"]["results"]] == ["GB"]
        assert payload["title"] == "The Matrix"

    def test_fetched_at_defaults_to_now_and_can_be_set(self):
        store(load("the_matrix"))
        assert Film.objects.get(tmdb_id=603).fetched_at is not None

        moment = datetime(2026, 12, 11, 9, 30, tzinfo=UTC)
        store(load("the_matrix"), fetched_at=moment)

        assert Film.objects.get(tmdb_id=603).fetched_at == moment
        assert RawResponse.objects.get(film_id=603).fetched_at == moment


class TestReloading:
    def test_storing_twice_changes_nothing(self):
        store(load("the_matrix"))
        first = counts()

        store(load("the_matrix"))

        assert counts() == first

    def test_a_changed_film_replaces_its_old_rows(self):
        payload = load("the_matrix")
        store(payload)

        changed = copy.deepcopy(payload)
        changed["title"] = "The Matrix (Remastered)"
        changed["genres"] = [changed["genres"][0]]
        changed["keywords"]["keywords"] = changed["keywords"]["keywords"][:3]
        changed["credits"]["cast"] = changed["credits"]["cast"][1:]
        changed["alternative_titles"]["titles"] = []
        store(changed)

        film = Film.objects.get(tmdb_id=603)
        assert film.title == "The Matrix (Remastered)"
        assert film.genres.count() == 1
        assert film.keywords.count() == 3
        assert film.cast.count() == 10
        assert not film.cast.filter(person__name="Keanu Reeves").exists()
        assert film.alternative_titles.count() == 0

    def test_a_changed_person_is_updated_in_place(self):
        payload = load("the_matrix")
        store(payload)
        changed = copy.deepcopy(payload)
        for credit in changed["credits"]["cast"]:
            if credit["name"] == "Keanu Reeves":
                credit["popularity"] = 99.5

        store(changed)

        assert Person.objects.filter(name="Keanu Reeves").count() == 1
        assert Person.objects.get(name="Keanu Reeves").popularity == 99.5


class TestSharedRows:
    def test_a_person_in_two_films_is_stored_once(self):
        store(load("the_matrix"))
        store(load("cloud_atlas"))

        lana = Person.objects.filter(name="Lana Wachowski")
        assert lana.count() == 1
        assert lana.get().crew_credits.values("film_id").distinct().count() == 2

    def test_films_in_one_collection_share_a_row(self):
        matrix = load("the_matrix")
        sequel = copy.deepcopy(matrix)
        sequel["id"] = 604
        sequel["title"] = "The Matrix Reloaded"
        # Credit ids are unique to a film, so give the sequel its own.
        for kind in ("cast", "crew"):
            for credit in sequel["credits"][kind]:
                credit["credit_id"] += "-sequel"

        store(matrix)
        store(sequel)

        assert Film.objects.count() == 2
        assert Collection.objects.count() == 1
        assert Genre.objects.count() == 2
        assert Film.objects.filter(collection_id=2344).count() == 2

    def test_a_director_who_acts_is_one_person_with_both_credits(self):
        store(load("unforgiven"))

        eastwood = Person.objects.get(name="Clint Eastwood")
        assert eastwood.cast_credits.count() == 1
        assert eastwood.crew_credits.filter(job="Director").count() == 1
        assert eastwood.crew_credits.count() >= 2

    def test_a_person_with_several_crew_jobs_has_several_rows(self):
        store(load("the_room"))

        wiseau = Person.objects.get(name="Tommy Wiseau")
        jobs = list(wiseau.crew_credits.values_list("job", flat=True))
        assert len(jobs) == len(set(jobs)) >= 2


class TestMissingData:
    def test_a_sparse_film_is_stored_with_nulls(self):
        payload = make_payload(
            id=42,
            budget=0,
            runtime=0,
            release_date="",
            overview="",
            imdb_id="",
            belongs_to_collection=None,
        )

        film = store(payload)

        film.refresh_from_db()
        assert film.budget is None
        assert film.runtime is None
        assert film.release_date is None
        assert film.overview is None
        assert film.imdb_id is None
        assert film.collection is None
        assert film.uk_release_date is None
        assert film.cast.count() == 0

    def test_two_films_may_share_an_imdb_id(self):
        store(make_payload(id=1, imdb_id="tt0000001"))
        store(make_payload(id=2, imdb_id="tt0000001"))

        assert Film.objects.filter(imdb_id="tt0000001").count() == 2

    def test_a_person_with_unspecified_gender_keeps_the_code(self):
        payload = make_payload(
            credits={
                "cast": [{**cast_credit(1, 0), "gender": 0}],
                "crew": [crew_credit(2, "Director")],
            }
        )

        store(payload)

        assert Person.objects.get(id=1).gender == Person.Gender.UNSPECIFIED
        assert Person.objects.get(id=2).gender == Person.Gender.MALE


class TestFailureLeavesNothingBehind:
    def test_an_error_part_way_rolls_back_the_whole_film(self, monkeypatch):
        parsed = parse_film(load("the_matrix"))

        def explode(*args, **kwargs):
            raise RuntimeError("database went away")

        monkeypatch.setattr(AlternativeTitle.objects, "bulk_create", explode)

        with pytest.raises(RuntimeError):
            store_film(parsed)

        assert counts() == dict.fromkeys(counts(), 0)
