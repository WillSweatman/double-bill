from datetime import date

import httpx
import pytest

from double_bill.catalogue.models import (
    AlternativeTitle,
    Film,
    IngestQueue,
    Person,
    RawResponse,
)
from double_bill.ingest.bulk import (
    fetch_pending,
    popular_stored,
    prune_ineligible,
    reset_failed,
)
from double_bill.ingest.tmdb import TmdbError, TmdbNotFoundError
from tests.builders import load, make_payload

pytestmark = pytest.mark.django_db


class FakeSource:
    """Stands in for TmdbClient. Unlisted ids come back as simple valid films."""

    def __init__(self, responses=None):
        self.responses = responses or {}
        self.calls: list[int] = []

    def get_movie(self, tmdb_id: int) -> dict:
        self.calls.append(tmdb_id)
        response = self.responses.get(tmdb_id, make_payload(id=tmdb_id))
        if isinstance(response, Exception):
            raise response
        return response


def queue(tmdb_id, popularity=None, popular=False, oscar=False, status="pending"):
    return IngestQueue.objects.create(
        tmdb_id=tmdb_id,
        popularity=popularity,
        in_popularity_top=popular,
        oscar_nominee=oscar,
        status=status,
    )


def run(source, **kwargs):
    kwargs.setdefault("sleep", lambda seconds: None)
    return fetch_pending(source, **kwargs)


def status_of(tmdb_id) -> str:
    return IngestQueue.objects.get(tmdb_id=tmdb_id).status


class TestStoring:
    def test_fetches_and_stores_pending_films(self):
        queue(1, 10.0, popular=True)
        queue(2, 5.0, popular=True)

        result = run(FakeSource())

        assert result.stored == 2
        assert {f.tmdb_id for f in Film.objects.all()} == {1, 2}
        assert RawResponse.objects.count() == 2
        assert {q.status for q in IngestQueue.objects.all()} == {"fetched"}
        assert IngestQueue.objects.get(tmdb_id=1).attempts == 1

    def test_a_real_film_is_stored_in_full(self):
        queue(603, 45.0, popular=True)

        run(FakeSource({603: load("the_matrix")}))

        film = Film.objects.get(tmdb_id=603)
        assert film.cast.count() == 10
        assert film.crew.count() == 8
        assert film.uk_certification == "15"


class TestSkipping:
    @pytest.mark.parametrize(
        ("overrides", "reason"),
        [
            ({"status": "Post Production"}, "not_released"),
            ({"genres": [{"id": 10770, "name": "TV Movie"}]}, "tv_movie"),
            ({"runtime": 25}, "short"),
            ({"runtime": 0}, "no_runtime"),
        ],
    )
    def test_ineligible_films_are_marked_and_not_stored(self, overrides, reason):
        queue(5, 1.0, popular=True)

        result = run(FakeSource({5: make_payload(id=5, **overrides)}))

        row = IngestQueue.objects.get(tmdb_id=5)
        assert (row.status, row.skip_reason) == ("skipped", reason)
        assert result.skipped[reason] == 1
        assert not Film.objects.exists()
        assert not RawResponse.objects.exists()

    def test_skipped_films_do_not_count_towards_the_target(self):
        queue(1, 9.0, popular=True)
        queue(2, 8.0, popular=True)
        queue(3, 7.0, popular=True)
        source = FakeSource({1: make_payload(id=1, runtime=10)})

        run(source, target=2)

        assert source.calls == [1, 2, 3]
        assert popular_stored() == 2


class TestErrors:
    def test_a_missing_film_is_marked_not_found(self):
        queue(7, 1.0, popular=True)

        result = run(FakeSource({7: TmdbNotFoundError("TMDB returned 404")}))

        row = IngestQueue.objects.get(tmdb_id=7)
        assert row.status == "not_found"
        assert "404" in row.last_error
        assert result.not_found == 1

    def test_one_failure_is_recorded_and_the_run_carries_on(self):
        queue(1, 9.0, popular=True)
        queue(2, 8.0, popular=True)
        source = FakeSource({1: TmdbError("TMDB returned 500")})

        result = run(source)

        assert (result.failed, result.stored) == (1, 1)
        failed = IngestQueue.objects.get(tmdb_id=1)
        assert failed.status == "failed"
        assert "TmdbError" in failed.last_error
        assert status_of(2) == "fetched"

    def test_network_errors_are_recorded_as_failures(self):
        queue(1, 1.0, popular=True)

        run(FakeSource({1: httpx.ConnectError("no route")}))

        assert status_of(1) == "failed"

    def test_a_response_for_a_different_film_is_a_failure(self):
        queue(1, 1.0, popular=True)

        run(FakeSource({1: make_payload(id=999)}))

        row = IngestQueue.objects.get(tmdb_id=1)
        assert row.status == "failed"
        assert "999" in row.last_error
        assert not Film.objects.exists()

    def test_text_the_database_cannot_hold_is_a_failure_not_a_crash(self):
        queue(1, 9.0, popular=True)
        queue(2, 8.0, popular=True)
        source = FakeSource({1: make_payload(id=1, title="bad\x00title")})

        result = run(source)

        assert status_of(1) == "failed"
        assert status_of(2) == "fetched"
        assert result.failed == 1
        assert not Film.objects.filter(tmdb_id=1).exists()

    def test_stops_after_too_many_failures_in_a_row(self):
        for i in range(1, 8):
            queue(i, float(10 - i), popular=True)
        source = FakeSource({i: TmdbError("down") for i in range(1, 8)})

        result = run(source, max_failures=3)

        assert result.failed == 3
        assert result.stopped_early is not None
        assert len(source.calls) == 3
        assert IngestQueue.objects.filter(status="pending").count() == 4

    def test_a_success_resets_the_failure_streak(self):
        for i in range(1, 7):
            queue(i, float(10 - i), popular=True)
        source = FakeSource(
            {1: TmdbError("x"), 2: TmdbError("x"), 4: TmdbError("x"), 5: TmdbError("x")}
        )

        result = run(source, max_failures=3)

        assert result.stopped_early is None
        assert result.failed == 4

    def test_failed_films_can_be_requeued(self):
        queue(1, 1.0, popular=True)
        run(FakeSource({1: TmdbError("x")}))

        assert reset_failed() == 1
        run(FakeSource())

        assert status_of(1) == "fetched"


class TestOrderAndTarget:
    def test_most_popular_first_with_ties_by_id(self):
        queue(30, 5.0, popular=True)
        queue(10, 5.0, popular=True)
        queue(20, 9.0, popular=True)
        queue(40, None, popular=True)
        source = FakeSource()

        run(source)

        assert source.calls == [20, 10, 30, 40]

    def test_stops_the_popularity_list_at_the_target(self):
        for i in range(1, 6):
            queue(i, float(10 - i), popular=True)
        source = FakeSource()

        run(source, target=3)

        assert source.calls == [1, 2, 3]
        assert IngestQueue.objects.filter(status="pending").count() == 2

    def test_oscar_nominees_are_fetched_after_the_target_is_reached(self):
        queue(1, 9.0, popular=True)
        queue(2, 8.0, popular=True)
        queue(3, 7.0, popular=True)
        queue(900, 0.5, oscar=True)
        queue(901, None, oscar=True)
        source = FakeSource()

        run(source, target=2)

        assert source.calls == [1, 2, 900, 901]
        assert status_of(3) == "pending"

    def test_a_film_in_both_lists_is_fetched_once(self):
        queue(1, 9.0, popular=True, oscar=True)
        source = FakeSource()

        run(source, target=5)

        assert source.calls == [1]
        assert popular_stored() == 1

    def test_limit_caps_the_rows_handled(self):
        for i in range(1, 6):
            queue(i, float(10 - i), popular=True)
        source = FakeSource()

        result = run(source, limit=2)

        assert source.calls == [1, 2]
        assert result.processed == 2


class TestResuming:
    def test_finished_rows_are_not_fetched_again(self):
        queue(1, 9.0, popular=True, status="fetched")
        queue(2, 8.0, popular=True, status="skipped")
        queue(3, 7.0, popular=True, status="not_found")
        queue(4, 6.0, popular=True)
        source = FakeSource()

        run(source)

        assert source.calls == [4]

    def test_films_stored_in_an_earlier_run_count_towards_the_target(self):
        queue(1, 9.0, popular=True, status="fetched")
        queue(2, 8.0, popular=True)
        queue(3, 7.0, popular=True)
        source = FakeSource()

        run(source, target=2)

        assert source.calls == [2]

    def test_running_twice_changes_nothing_the_second_time(self):
        queue(1, 9.0, popular=True)
        run(FakeSource())

        source = FakeSource()
        result = run(source)

        assert source.calls == []
        assert result.processed == 0
        assert Film.objects.count() == 1


class TestPacing:
    def test_requests_are_spaced_by_the_rate(self):
        for i in range(1, 5):
            queue(i, float(10 - i), popular=True)
        waits = []

        fetch_pending(FakeSource(), rate=10, sleep=waits.append, clock=lambda: 0.0)

        assert waits == [pytest.approx(0.1)] * 3

    def test_no_waiting_when_enough_time_has_passed(self):
        for i in range(1, 4):
            queue(i, float(10 - i), popular=True)
        times = iter(range(0, 100, 5))
        waits = []

        fetch_pending(
            FakeSource(), rate=10, sleep=waits.append, clock=lambda: float(next(times))
        )

        assert waits == []

    def test_progress_is_reported_at_intervals(self):
        for i in range(1, 8):
            queue(i, float(10 - i), popular=True)
        seen = []

        run(FakeSource(), progress=lambda r: seen.append(r.processed), report_every=3)

        assert seen == [3, 6]

class TestLongText:
    def test_a_long_alternative_title_note_is_stored(self):
        queue(1, 1.0, popular=True)
        note = "No és el nom oficial, però per influència del castellà s'ho pensen."
        payload = make_payload(
            id=1,
            alternative_titles={
                "titles": [{"title": "Alien", "iso_3166_1": "ES", "type": note}]
            },
        )

        run(FakeSource({1: payload}))

        assert status_of(1) == "fetched"
        assert AlternativeTitle.objects.get(film_id=1).type == note

    def test_a_country_name_in_place_of_a_code_is_stored(self):
        queue(1, 1.0, popular=True)
        titles = [
            {"title": "Borna identitāte", "iso_3166_1": "Latvia", "type": ""},
            {"title": "Bourne", "iso_3166_1": "Türkei", "type": ""},
        ]
        payload = make_payload(id=1, alternative_titles={"titles": titles})

        run(FakeSource({1: payload}))

        assert status_of(1) == "fetched"
        assert set(AlternativeTitle.objects.values_list("country", flat=True)) == {
            "Latvia",
            "Türkei",
        }

    def test_a_long_certification_is_stored(self):
        queue(1, 1.0, popular=True)
        release = {
            "release_date": "1999-01-01T00:00:00.000Z",
            "type": 3,
            "certification": "Not suitable for under 18s",
        }
        payload = make_payload(
            id=1,
            release_dates={
                "results": [{"iso_3166_1": "GB", "release_dates": [release]}]
            },
        )

        run(FakeSource({1: payload}))

        assert Film.objects.get(tmdb_id=1).uk_certification.startswith("Not suitable")


class TestFutureReleases:
    def test_a_film_dated_after_today_is_skipped(self):
        queue(1, 9.0, popular=True)
        payload = make_payload(id=1, release_date="2999-01-01")

        result = run(FakeSource({1: payload}))

        assert IngestQueue.objects.get(tmdb_id=1).skip_reason == "not_released"
        assert result.skipped["not_released"] == 1
        assert not Film.objects.exists()


class TestPrune:
    def store(self, payload):
        from double_bill.ingest.load import store_film
        from double_bill.ingest.parse import parse_film

        store_film(parse_film(payload))
        queue(payload["id"], 1.0, popular=True, status="fetched")

    def test_removes_films_that_no_longer_pass_and_marks_the_queue(self):
        self.store(make_payload(id=1, release_date="2026-12-15"))
        self.store(make_payload(id=2, release_date="2026-01-01"))

        removed = prune_ineligible(today=date(2026, 12, 11))

        assert removed == {"not_released": 1}
        assert list(Film.objects.values_list("tmdb_id", flat=True)) == [2]
        row = IngestQueue.objects.get(tmdb_id=1)
        assert (row.status, row.skip_reason) == ("skipped", "not_released")
        assert status_of(2) == "fetched"

    def test_removes_the_films_other_rows_and_orphaned_people_only(self):
        from tests.builders import cast_credit

        shared = cast_credit(10, 0, "a")
        only_future = cast_credit(11, 1, "b")
        self.store(
            make_payload(
                id=1,
                release_date="2026-12-15",
                credits={"cast": [shared, only_future], "crew": []},
            )
        )
        self.store(
            make_payload(
                id=2,
                release_date="2026-01-01",
                credits={"cast": [cast_credit(10, 0, "c")], "crew": []},
            )
        )

        prune_ineligible(today=date(2026, 12, 11))

        assert not RawResponse.objects.filter(film_id=1).exists()
        assert RawResponse.objects.filter(film_id=2).exists()
        assert set(Person.objects.values_list("id", flat=True)) == {10}

    def test_does_nothing_when_every_film_passes(self):
        self.store(make_payload(id=1, release_date="2026-01-01"))

        assert prune_ineligible(today=date(2026, 12, 11)) == {}
        assert Film.objects.count() == 1
