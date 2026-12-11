import json

import httpx
import pytest

from double_bill.catalogue.models import Film, OscarNomination
from double_bill.ingest.oscars import (
    CATEGORY_BY_AWARD,
    FILMS_FILE,
    NOMINATIONS_FILE,
    NominationRecord,
    _bindings,
    download_oscars,
    parse_nominations,
    read_nominee_films,
    store_nominations,
)

ENTITY = "http://www.wikidata.org/entity/"
ACTOR, PICTURE, SUPPORTING = "Q103916", "Q102427", "Q106291"


def row(award=ACTOR, kind="win", tmdb="603", person=None, when="2020") -> dict:
    result = {
        "award": {"value": ENTITY + award},
        "kind": {"value": kind},
        "film": {"value": ENTITY + "Q1"},
    }
    if tmdb is not None:
        result["tmdb"] = {"value": tmdb}
    if person is not None:
        result["personLabel"] = {"value": person}
    if when is not None:
        result["when"] = {"value": f"{when}-03-04T00:00:00Z"}
    return result


def write(path, rows: list[dict]):
    path.write_text(
        json.dumps({"results": {"bindings": rows}}), encoding="utf-8"
    )
    return path


def parse(tmp_path, rows):
    return parse_nominations(write(tmp_path / "n.json", rows))


class TestNomineeFilms:
    def test_ids_are_unique_sorted_and_missing_ones_counted(self, tmp_path):
        path = write(
            tmp_path / "f.json",
            [
                {"tmdb": {"value": "20"}},
                {"tmdb": {"value": "10"}},
                {"tmdb": {"value": "20"}},
                {},
            ],
        )

        films = read_nominee_films(path)

        assert films.tmdb_ids == [10, 20]
        assert films.without_tmdb_id == 1


class TestParseNominations:
    def test_a_winner_listed_as_win_and_nomination_is_one_won_record(self, tmp_path):
        records = parse(
            tmp_path,
            [
                row(kind="win", person="Rami Malek"),
                row(kind="nom", person="Rami Malek"),
                row(kind="win", person=None),
            ],
        )

        assert records == [
            NominationRecord(603, "best_actor", 2020, True, "Rami Malek")
        ]

    def test_two_nominees_from_one_film_keep_their_own_result(self, tmp_path):
        records = parse(
            tmp_path,
            [
                row(SUPPORTING, "win", person="Winner"),
                row(SUPPORTING, "nom", person="Winner"),
                row(SUPPORTING, "nom", person="Loser"),
                row(SUPPORTING, "win", person=None),
            ],
        )

        assert {(r.nominee, r.won) for r in records} == {
            ("Winner", True),
            ("Loser", False),
        }

    def test_best_picture_has_no_nominee_even_if_producers_are_listed(self, tmp_path):
        records = parse(
            tmp_path,
            [
                row(PICTURE, "win", person="A Producer"),
                row(PICTURE, "nom", person="Another Producer"),
                row(PICTURE, "win", person=None),
            ],
        )

        assert records == [NominationRecord(603, "best_picture", 2020, True, "")]

    def test_a_nomination_with_no_name_anywhere_is_kept_nameless(self, tmp_path):
        records = parse(tmp_path, [row(kind="nom", person=None)])

        assert records == [NominationRecord(603, "best_actor", 2020, False, "")]

    def test_unlabelled_wikidata_ids_are_not_used_as_names(self, tmp_path):
        records = parse(tmp_path, [row(kind="nom", person="Q5066520")])

        assert records[0].nominee == ""

    def test_missing_ceremony_year_is_kept_as_none(self, tmp_path):
        records = parse(tmp_path, [row(kind="nom", person="Someone", when=None)])

        assert records[0].ceremony_year is None

    def test_a_copy_with_no_year_is_merged_into_the_dated_one(self, tmp_path):
        records = parse(
            tmp_path,
            [
                row(PICTURE, "nom", when=None),
                row(PICTURE, "win", when="2001"),
            ],
        )

        assert records == [NominationRecord(603, "best_picture", 2001, True, "")]

    def test_one_nomination_listed_under_two_years_keeps_the_later(self, tmp_path):
        records = parse(
            tmp_path,
            [
                row(kind="nom", person="Mary Pickford", when="1929"),
                row(kind="win", person="Mary Pickford", when="1930"),
            ],
        )

        assert records == [
            NominationRecord(603, "best_actor", 1930, True, "Mary Pickford")
        ]

    def test_different_people_in_different_years_stay_separate(self, tmp_path):
        records = parse(
            tmp_path,
            [
                row(kind="nom", person="Person A", when="1990"),
                row(kind="nom", person="Person B", when="1995"),
            ],
        )

        assert [(r.nominee, r.ceremony_year) for r in records] == [
            ("Person A", 1990),
            ("Person B", 1995),
        ]

    def test_the_same_film_can_be_nominated_in_different_categories(self, tmp_path):
        records = parse(
            tmp_path,
            [row(ACTOR, "nom", person="A"), row(SUPPORTING, "nom", person="A")],
        )

        assert {r.category for r in records} == {"best_actor", "best_supporting_actor"}
    def test_all_cinematography_awards_share_one_category(self, tmp_path):
        records = parse(
            tmp_path,
            [
                row("Q131520", "nom", tmdb="1", person="A"),
                row("Q21995139", "nom", tmdb="2", person="B"),
                row("Q21995136", "nom", tmdb="3", person="C"),
            ],
        )

        assert {r.category for r in records} == {"best_cinematography"}
        assert len(records) == 3

    def test_unknown_awards_and_films_without_a_tmdb_id_are_skipped(self, tmp_path):
        records = parse(
            tmp_path,
            [row("Q999999", "nom"), row(kind="nom", tmdb=None), row(kind="nom")],
        )

        assert len(records) == 1

    def test_every_tracked_award_maps_to_a_known_category(self):
        valid = {c.value for c in OscarNomination.Category}
        assert {c.value for c in CATEGORY_BY_AWARD.values()} <= valid
        assert len(set(CATEGORY_BY_AWARD.values())) == len(valid)


@pytest.mark.django_db
class TestStoreNominations:
    def make_film(self, tmdb_id):
        from datetime import UTC, datetime

        return Film.objects.create(
            tmdb_id=tmdb_id, title=f"Film {tmdb_id}", fetched_at=datetime.now(UTC)
        )

    def records(self):
        return [
            NominationRecord(1, "best_picture", 2000, True, ""),
            NominationRecord(1, "best_actor", 2000, False, "Someone"),
            NominationRecord(2, "best_director", 2001, True, "Director"),
            NominationRecord(99, "best_actor", 2002, True, "Not Stored"),
        ]

    def test_stores_only_films_that_are_in_the_database(self):
        self.make_film(1)
        self.make_film(2)

        stored, skipped = store_nominations(self.records())

        assert (stored, skipped) == (3, 1)
        assert OscarNomination.objects.filter(film_id=1).count() == 2
        assert not OscarNomination.objects.filter(film_id=99).exists()

    def test_running_again_replaces_without_duplicating(self):
        self.make_film(1)
        self.make_film(2)
        store_nominations(self.records())

        changed = self.records()
        changed[1] = NominationRecord(1, "best_actor", 2000, True, "Someone")
        store_nominations(changed)

        assert OscarNomination.objects.count() == 3
        assert OscarNomination.objects.get(film_id=1, category="best_actor").won

    def test_a_film_can_have_two_nominees_in_one_category(self):
        self.make_film(1)
        records = [
            NominationRecord(1, "best_supporting_actress", 1980, True, "A"),
            NominationRecord(1, "best_supporting_actress", 1980, False, "B"),
        ]

        assert store_nominations(records) == (2, 0)


class TestDownload:
    def client(self, handler):
        return httpx.Client(transport=httpx.MockTransport(handler))

    def test_saves_the_film_list_and_the_merged_nominations(self, tmp_path):
        queries = []

        def handler(request):
            query = request.url.params["query"]
            queries.append(query)
            return httpx.Response(
                200, json={"results": {"bindings": [{"seen": {"value": query[:5]}}]}}
            )

        films, nominations = download_oscars(
            tmp_path / "oscars",
            self.client(handler),
            sleep=lambda seconds: None,
            pause=0,
        )

        assert (films.name, nominations.name) == (FILMS_FILE, NOMINATIONS_FILE)
        # One film-list query, then one nominations query per award.
        assert len(queries) == 1 + len(CATEGORY_BY_AWARD)
        for award in CATEGORY_BY_AWARD:
            assert sum(f"wd:{award} " in q for q in queries[1:]) == 1
        assert "wd:Q131520" in "".join(queries)
        assert len(_bindings(nominations)) == len(CATEGORY_BY_AWARD)

    def test_temporary_server_errors_are_retried(self, tmp_path):
        calls = []
        waits = []

        def handler(request):
            calls.append(1)
            if len(calls) <= 2:
                return httpx.Response(502)
            return httpx.Response(200, json={"results": {"bindings": []}})

        download_oscars(tmp_path, self.client(handler), sleep=waits.append, pause=0)

        assert waits == [5, 10]
        assert len(calls) == 2 + 1 + len(CATEGORY_BY_AWARD)

    def test_a_rate_limit_waits_as_long_as_wikidata_asks(self, tmp_path):
        calls = []
        waits = []

        def handler(request):
            calls.append(1)
            if len(calls) == 1:
                return httpx.Response(429, headers={"Retry-After": "42"})
            return httpx.Response(200, json={"results": {"bindings": []}})

        download_oscars(tmp_path, self.client(handler), sleep=waits.append, pause=0)

        assert waits == [42.0]

    def test_pauses_between_the_award_queries(self, tmp_path):
        waits = []
        client = self.client(
            lambda request: httpx.Response(200, json={"results": {"bindings": []}})
        )

        download_oscars(tmp_path, client, sleep=waits.append, pause=3)

        assert waits == [3] * len(CATEGORY_BY_AWARD)

    def test_a_persistent_failure_raises_and_saves_nothing(self, tmp_path):
        client = self.client(lambda request: httpx.Response(500))

        with pytest.raises(httpx.HTTPStatusError):
            download_oscars(tmp_path, client, sleep=lambda seconds: None, pause=0)

        assert list(tmp_path.iterdir()) == []

    def test_a_client_error_is_not_retried(self, tmp_path):
        calls = []

        def handler(request):
            calls.append(1)
            return httpx.Response(400)

        with pytest.raises(httpx.HTTPStatusError):
            download_oscars(
                tmp_path, self.client(handler), sleep=lambda s: None, pause=0
            )

        assert len(calls) == 1

    def test_an_unreadable_response_is_not_saved(self, tmp_path):
        client = self.client(
            lambda request: httpx.Response(200, content=b"<html>timeout</html>")
        )

        with pytest.raises(ValueError):
            download_oscars(tmp_path, client, sleep=lambda seconds: None, pause=0)

        assert list(tmp_path.iterdir()) == []

@pytest.mark.django_db
class TestLoadOscarsCommand:
    def rows(self):
        return [
            row(ACTOR, "win", tmdb="1", person="Winner", when="2020"),
            row(ACTOR, "nom", tmdb="1", person="Winner", when="2020"),
            row(PICTURE, "nom", tmdb="2", when="2021"),
            row(PICTURE, "win", tmdb="99", when="2022"),
        ]

    def make_film(self, tmdb_id):
        from datetime import UTC, datetime

        return Film.objects.create(
            tmdb_id=tmdb_id, title=f"Film {tmdb_id}", fetched_at=datetime.now(UTC)
        )

    def test_stores_nominations_for_the_films_we_have(self, tmp_path):
        from io import StringIO

        from django.core.management import call_command

        self.make_film(1)
        self.make_film(2)
        path = write(tmp_path / "nominations.json", self.rows())
        out = StringIO()

        call_command("load_oscars", file=str(path), stdout=out)

        assert OscarNomination.objects.count() == 2
        assert OscarNomination.objects.get(film_id=1).won is True
        assert "Stored 2" in out.getvalue()
        assert "1 belong to films that are not in the database" in out.getvalue()

    def test_running_twice_gives_the_same_result(self, tmp_path):
        from django.core.management import call_command

        self.make_film(1)
        path = write(tmp_path / "nominations.json", self.rows())

        call_command("load_oscars", file=str(path), stdout=None)
        call_command("load_oscars", file=str(path), stdout=None)

        assert OscarNomination.objects.count() == 1

    def test_a_missing_file_is_a_clear_error(self, tmp_path):
        from django.core.management import CommandError, call_command

        with pytest.raises(CommandError, match="fetch_oscars"):
            call_command("load_oscars", file=str(tmp_path / "missing.json"))
