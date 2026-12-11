import copy
from datetime import date

import pytest

from double_bill.ingest.parse import (
    CORE_CREW_JOBS,
    SkipReason,
    parse_film,
    skip_reason,
    uk_release,
)
from tests.builders import (
    cast_credit,
    crew_credit,
    gb_release,
    load,
    make_payload,
    release,
)


def names(parsed) -> dict[int, str]:
    return {person.id: person.name for person in parsed.people}


class TestTheMatrix:
    def test_film_fields(self):
        film = parse_film(load("the_matrix")).film

        assert film.tmdb_id == 603
        assert film.title == "The Matrix"
        assert film.imdb_id == "tt0133093"
        assert film.release_date == date(1999, 3, 31)
        assert film.runtime == 136
        assert film.budget == 63_000_000
        assert film.status == "Released"

    def test_genres_keywords_and_collection(self):
        parsed = parse_film(load("the_matrix"))

        assert [g.name for g in parsed.genres] == ["Action", "Science Fiction"]
        assert len(parsed.keywords) == 19
        assert parsed.collection is not None
        assert parsed.collection.name == "The Matrix Collection"
        assert parsed.film.collection_id == parsed.collection.id

    def test_cast_is_the_top_ten_by_billing_order(self):
        parsed = parse_film(load("the_matrix"))
        people = names(parsed)

        assert len(parsed.cast) == 10
        assert [c.billing_order for c in parsed.cast] == list(range(10))
        assert people[parsed.cast[0].person_id] == "Keanu Reeves"

    def test_crew_is_core_jobs_only(self):
        parsed = parse_film(load("the_matrix"))

        assert len(parsed.crew) == 8
        assert len({c.person_id for c in parsed.crew}) == 6
        assert {c.job for c in parsed.crew} <= CORE_CREW_JOBS
        assert "Executive Producer" not in {c.job for c in parsed.crew}

    def test_director_duo_has_one_row_each(self):
        parsed = parse_film(load("the_matrix"))
        people = names(parsed)

        directors = [people[c.person_id] for c in parsed.crew if c.job == "Director"]
        assert sorted(directors) == ["Lana Wachowski", "Lilly Wachowski"]

    def test_uk_release_and_certification(self):
        film = parse_film(load("the_matrix")).film

        assert film.uk_release_date == date(1999, 6, 11)
        assert film.uk_certification == "15"

    def test_alternative_titles(self):
        titles = parse_film(load("the_matrix")).alternative_titles

        assert len(titles) == 11
        assert len({(t.title, t.country) for t in titles}) == 11

    def test_raw_payload_keeps_only_uk_release_dates(self):
        payload = load("the_matrix")
        assert {r["iso_3166_1"] for r in payload["release_dates"]["results"]} == {
            "GB",
            "US",
        }

        parsed = parse_film(payload)

        raw_results = parsed.raw["release_dates"]["results"]
        assert {r["iso_3166_1"] for r in raw_results} == {"GB"}
        # The caller's payload is left untouched.
        assert len(payload["release_dates"]["results"]) == 2
        assert parsed.raw["credits"] == payload["credits"]

    def test_every_person_appears_once(self):
        parsed = parse_film(load("the_matrix"))
        ids = [p.id for p in parsed.people]

        assert len(ids) == len(set(ids))
        credited = {c.person_id for c in parsed.cast} | {
            c.person_id for c in parsed.crew
        }
        assert set(ids) == credited


@pytest.mark.parametrize(
    "name",
    ["the_matrix", "unforgiven", "no_country_for_old_men", "cloud_atlas", "the_room"],
)
def test_fixture_films_are_eligible(name):
    assert skip_reason(load(name)) is None


class TestPeopleInSeveralRoles:
    def test_director_who_acts_is_stored_once(self):
        parsed = parse_film(load("unforgiven"))
        people = names(parsed)
        eastwood = next(i for i, n in people.items() if n == "Clint Eastwood")

        assert [p.id for p in parsed.people].count(eastwood) == 1
        assert eastwood in {c.person_id for c in parsed.cast}
        assert "Director" in {c.job for c in parsed.crew if c.person_id == eastwood}

    def test_one_person_can_have_several_crew_rows(self):
        parsed = parse_film(load("the_room"))
        people = names(parsed)
        wiseau = next(i for i, n in people.items() if n == "Tommy Wiseau")

        jobs = [c.job for c in parsed.crew if c.person_id == wiseau]
        assert len(jobs) == len(set(jobs)) >= 2
        assert len({c.credit_id for c in parsed.crew}) == len(parsed.crew)

    def test_coen_brothers_are_both_directors(self):
        parsed = parse_film(load("no_country_for_old_men"))
        people = names(parsed)

        directors = {people[c.person_id] for c in parsed.crew if c.job == "Director"}
        assert directors == {"Joel Coen", "Ethan Coen"}

    def test_three_directors_and_the_crew_ceiling(self):
        parsed = parse_film(load("cloud_atlas"))
        people = names(parsed)

        directors = {people[c.person_id] for c in parsed.crew if c.job == "Director"}
        assert directors == {"Lana Wachowski", "Lilly Wachowski", "Tom Tykwer"}
        assert len({c.person_id for c in parsed.crew}) <= 10

    def test_several_roles_arrive_as_one_cast_credit(self):
        parsed = parse_film(load("cloud_atlas"))
        people = names(parsed)

        hanks = [c for c in parsed.cast if people[c.person_id] == "Tom Hanks"]
        assert len(hanks) == 1
        assert " / " in hanks[0].character

    def test_late_uk_release_date(self):
        film = parse_film(load("the_room")).film

        assert film.release_date == date(2003, 6, 27)
        assert film.uk_release_date == date(2009, 8, 18)
        assert film.uk_certification == "18"


class TestMissingData:
    def test_zeros_and_empty_strings_become_none(self):
        payload = make_payload(
            budget=0,
            revenue=0,
            runtime=0,
            release_date="",
            overview="",
            tagline="  ",
            imdb_id="",
            original_title="",
            poster_path=None,
            belongs_to_collection=None,
        )

        parsed = parse_film(payload)

        film = parsed.film
        assert film.budget is None
        assert film.revenue is None
        assert film.runtime is None
        assert film.release_date is None
        assert film.overview is None
        assert film.tagline is None
        assert film.imdb_id is None
        assert film.original_title is None
        assert film.poster_path is None
        assert parsed.collection is None
        assert film.collection_id is None

    def test_sparse_film_has_empty_collections(self):
        parsed = parse_film(make_payload())

        assert parsed.cast == []
        assert parsed.crew == []
        assert parsed.people == []
        assert parsed.keywords == []
        assert parsed.alternative_titles == []
        assert parsed.film.uk_release_date is None
        assert parsed.film.uk_certification is None

    def test_fewer_than_ten_cast_are_all_kept(self):
        credits = {"cast": [cast_credit(i, i) for i in range(1, 5)], "crew": []}

        parsed = parse_film(make_payload(credits=credits))

        assert len(parsed.cast) == 4

    def test_credits_without_a_person_or_job_are_skipped(self):
        credits = {
            "cast": [
                cast_credit(1, 0),
                {"name": "No id", "credit_id": "x", "order": 1},
            ],
            "crew": [
                crew_credit(2, "Director"),
                {**crew_credit(3, "Editor"), "job": ""},
                {**crew_credit(4, "Editor"), "credit_id": ""},
            ],
        }

        parsed = parse_film(make_payload(credits=credits))

        assert len(parsed.cast) == 1
        assert [c.job for c in parsed.crew] == ["Director"]

    def test_gender_is_stored_as_given_or_none(self):
        credits = {
            "cast": [
                cast_credit(1, 0),
                {**cast_credit(2, 1), "gender": 0},
                {**cast_credit(3, 2), "gender": None},
            ],
            "crew": [],
        }

        parsed = parse_film(make_payload(credits=credits))

        assert {p.id: p.gender for p in parsed.people} == {1: 1, 2: 0, 3: None}


class TestCreditLimits:
    def test_cast_is_limited_to_ten_in_billing_order(self):
        # Supplied out of order to check that billing order decides, not position.
        cast = [cast_credit(i, 14 - i) for i in range(15)]

        parsed = parse_film(make_payload(credits={"cast": cast, "crew": []}))

        assert [c.billing_order for c in parsed.cast] == list(range(10))

    def test_a_repeated_person_keeps_only_the_first_cast_credit(self):
        cast = [
            cast_credit(1, 0, "first"),
            cast_credit(2, 1),
            cast_credit(1, 2, "second"),
        ]

        parsed = parse_film(make_payload(credits={"cast": cast, "crew": []}))

        assert [c.credit_id for c in parsed.cast if c.person_id == 1] == ["first"]
        assert len(parsed.cast) == 2

    def test_producers_are_capped_at_three_in_api_order(self):
        crew = [crew_credit(i, "Producer") for i in range(1, 6)]

        parsed = parse_film(make_payload(credits={"cast": [], "crew": crew}))

        assert [c.person_id for c in parsed.crew] == [1, 2, 3]

    def test_non_core_jobs_are_dropped(self):
        crew = [
            crew_credit(1, "Executive Producer"),
            crew_credit(2, "Stunts"),
            crew_credit(3, "Editor"),
        ]

        parsed = parse_film(make_payload(credits={"cast": [], "crew": crew}))

        assert [c.job for c in parsed.crew] == ["Editor"]

    def test_duplicate_crew_credits_are_kept_once(self):
        crew = [crew_credit(1, "Editor", "same"), crew_credit(1, "Editor", "same")]

        parsed = parse_film(make_payload(credits={"cast": [], "crew": crew}))

        assert len(parsed.crew) == 1


class TestAlternativeTitles:
    def test_blank_titles_and_duplicates_are_dropped(self):
        titles = [
            {"title": "Le Film", "iso_3166_1": "FR", "type": ""},
            {"title": "Le Film", "iso_3166_1": "FR", "type": "dup"},
            {"title": "Le Film", "iso_3166_1": "CA", "type": ""},
            {"title": "", "iso_3166_1": "DE", "type": ""},
        ]

        parsed = parse_film(make_payload(alternative_titles={"titles": titles}))

        assert [(t.title, t.country) for t in parsed.alternative_titles] == [
            ("Le Film", "FR"),
            ("Le Film", "CA"),
        ]

    def test_missing_country_becomes_an_empty_string(self):
        titles = [{"title": "Untitled", "iso_3166_1": None, "type": None}]

        parsed = parse_film(make_payload(alternative_titles={"titles": titles}))

        record = parsed.alternative_titles[0]
        assert (record.country, record.type) == ("", "")


class TestUkRelease:
    def test_earliest_theatrical_release_wins(self):
        payload = make_payload(
            release_dates=gb_release(
                release("2021-12-03", 3),
                release("1999-06-11", 3),
                release("1999-01-01", 5),
            )
        )

        assert uk_release(payload) == (date(1999, 6, 11), "15")

    def test_limited_release_is_the_fallback(self):
        payload = make_payload(
            release_dates=gb_release(
                release("2005-05-05", 2, "12A"), release("2004-01-01", 4)
            )
        )

        assert uk_release(payload) == (date(2005, 5, 5), "12A")

    def test_certification_falls_back_to_another_uk_entry(self):
        payload = make_payload(
            release_dates=gb_release(
                release("2000-01-01", 3, ""), release("2010-01-01", 5, "PG")
            )
        )

        assert uk_release(payload) == (date(2000, 1, 1), "PG")

    def test_no_uk_entry_gives_none(self):
        us_only = {
            "results": [
                {"iso_3166_1": "US", "release_dates": [release("2000-01-01", 3, "R")]}
            ]
        }

        assert uk_release(make_payload(release_dates=us_only)) == (None, None)

    def test_only_non_theatrical_releases_give_a_certification_but_no_date(self):
        payload = make_payload(release_dates=gb_release(release("2010-01-01", 5, "18")))

        assert uk_release(payload) == (None, "18")


class TestSkipReason:
    @pytest.mark.parametrize(
        ("overrides", "expected"),
        [
            ({}, None),
            ({"status": "Post Production"}, SkipReason.NOT_RELEASED),
            ({"status": "Rumored"}, SkipReason.NOT_RELEASED),
            ({"genres": [{"id": 10770, "name": "TV Movie"}]}, SkipReason.TV_MOVIE),
            ({"runtime": 0}, SkipReason.NO_RUNTIME),
            ({"runtime": None}, SkipReason.NO_RUNTIME),
            ({"runtime": 39}, SkipReason.SHORT),
            ({"runtime": 40}, None),
            (
                {"runtime": 25, "genres": [{"id": 10770, "name": "TV Movie"}]},
                SkipReason.TV_MOVIE,
            ),
            ({"status": "Post Production", "runtime": 0}, SkipReason.NOT_RELEASED),
        ],
    )
    def test_reasons(self, overrides, expected):
        assert skip_reason(make_payload(**overrides)) == expected

    def test_a_release_date_after_today_is_not_released(self):
        payload = make_payload(release_date="2026-12-15")

        assert skip_reason(payload, today=date(2026, 12, 11)) == SkipReason.NOT_RELEASED
        assert skip_reason(payload, today=date(2026, 12, 15)) is None
        assert skip_reason(payload, today=date(2027, 1, 1)) is None

    def test_a_missing_release_date_is_not_held_against_a_film(self):
        payload = make_payload(release_date="")

        assert skip_reason(payload, today=date(2026, 12, 11)) is None

    def test_reasons_match_the_queue_values(self):
        assert {r.value for r in SkipReason} == {
            "not_released",
            "tv_movie",
            "no_runtime",
            "short",
        }


def test_parsing_does_not_change_the_payload():
    payload = load("cloud_atlas")
    before = copy.deepcopy(payload)

    parse_film(payload)

    assert payload == before
