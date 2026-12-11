import gzip
import json
from datetime import date

import httpx
import pytest

from double_bill.catalogue.models import IngestQueue
from double_bill.ingest.export import (
    ExportRow,
    download_export,
    export_date,
    export_name,
    queue_oscar_nominees,
    queue_popular,
    rank,
    read_export,
)

DAY = date(2026, 12, 11)


def write_export(path, lines: list[str]):
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def record(tmdb_id, popularity, **flags) -> str:
    return json.dumps(
        {
            "id": tmdb_id,
            "original_title": f"Film {tmdb_id}",
            "popularity": popularity,
            "adult": False,
            "video": False,
            **flags,
        }
    )


class TestFileNames:
    def test_date_is_read_from_the_file_name(self):
        assert export_date("movie_ids_12_11_2026.json.gz") == DAY
        path = "data/raw/tmdb/movie_ids_01_02_2027.json"
        assert export_date(path) == date(2027, 1, 2)

    def test_other_names_are_rejected(self):
        with pytest.raises(ValueError):
            export_date("tv_series_ids_12_11_2026.json.gz")

    def test_name_round_trips(self):
        assert export_name(DAY) == "movie_ids_12_11_2026.json.gz"
        assert export_date(export_name(DAY)) == DAY


class TestReadExport:
    def test_adult_and_video_entries_are_dropped_and_counted(self, tmp_path):
        path = tmp_path / "movie_ids_12_11_2026.json.gz"
        write_export(
            path,
            [
                record(1, 50.0),
                record(2, 40.0, video=True),
                record(3, 30.0, adult=True),
                record(4, 20.0),
            ],
        )

        reading = read_export(path)

        assert [r.tmdb_id for r in reading.rows] == [1, 4]
        assert (reading.total, reading.adult, reading.video) == (4, 1, 1)

    def test_bad_lines_are_counted_and_skipped(self, tmp_path):
        path = tmp_path / "movie_ids_12_11_2026.json.gz"
        write_export(
            path,
            [
                record(1, 5.0),
                "not json at all",
                json.dumps({"popularity": 3.0}),
                json.dumps({"id": "7", "popularity": 3.0}),
                json.dumps({"id": True, "popularity": 3.0}),
                json.dumps({"id": 8, "popularity": "lots"}),
                "",
                record(9, 1.0),
            ],
        )

        reading = read_export(path)

        assert [r.tmdb_id for r in reading.rows] == [1, 9]
        assert reading.invalid == 5
        assert reading.total == 7

    def test_missing_popularity_counts_as_zero(self, tmp_path):
        path = tmp_path / "movie_ids_12_11_2026.json.gz"
        write_export(path, [json.dumps({"id": 5})])

        assert read_export(path).rows == [ExportRow(5, 0.0)]


class TestRank:
    def test_most_popular_first_with_ties_broken_by_id(self):
        rows = [ExportRow(30, 3.0), ExportRow(10, 3.0), ExportRow(20, 9.0)]

        assert [r.tmdb_id for r in rank(rows)] == [20, 10, 30]

    def test_ranking_does_not_depend_on_input_order(self):
        rows = [ExportRow(i, float(i % 3)) for i in range(1, 20)]

        assert rank(rows) == rank(list(reversed(rows)))


@pytest.mark.django_db
class TestQueue:
    def rows(self):
        return [ExportRow(i, float(100 - i)) for i in range(1, 11)]

    def test_queues_the_top_films(self):
        assert queue_popular(self.rows(), 4, DAY) == 4

        queued = IngestQueue.objects.order_by("tmdb_id")
        assert [q.tmdb_id for q in queued] == [1, 2, 3, 4]
        assert all(q.in_popularity_top and not q.oscar_nominee for q in queued)
        assert all(q.status == "pending" and q.export_date == DAY for q in queued)
        assert IngestQueue.objects.get(tmdb_id=1).popularity == 99.0

    def test_rerunning_keeps_the_fetch_status(self):
        queue_popular(self.rows(), 4, DAY)
        IngestQueue.objects.filter(tmdb_id=2).update(status="fetched", attempts=1)

        queue_popular(self.rows(), 4, date(2027, 1, 1))

        row = IngestQueue.objects.get(tmdb_id=2)
        assert (row.status, row.attempts) == ("fetched", 1)
        assert row.export_date == date(2027, 1, 1)
        assert IngestQueue.objects.count() == 4

    def test_oscar_nominees_are_queued_with_their_popularity(self):
        queue_oscar_nominees([500, 501], {500: 2.5}, DAY)

        assert IngestQueue.objects.get(tmdb_id=500).popularity == 2.5
        assert IngestQueue.objects.get(tmdb_id=501).popularity is None
        assert IngestQueue.objects.filter(oscar_nominee=True).count() == 2
        assert not IngestQueue.objects.filter(in_popularity_top=True).exists()

    def test_a_film_in_both_lists_is_queued_once_with_both_flags(self):
        queue_popular(self.rows(), 4, DAY)

        queue_oscar_nominees([3, 500], {3: 97.0}, DAY)
        queue_popular(self.rows(), 4, DAY)

        both = IngestQueue.objects.get(tmdb_id=3)
        assert both.in_popularity_top and both.oscar_nominee
        assert IngestQueue.objects.count() == 5

    def test_duplicate_nominee_ids_are_queued_once(self):
        assert queue_oscar_nominees([7, 7, 7], {}, DAY) == 1


class TestDownload:
    def test_saves_the_file_under_its_dated_name(self, tmp_path):
        seen = {}

        def handler(request):
            seen["url"] = str(request.url)
            return httpx.Response(200, content=b"gzipped bytes")

        client = httpx.Client(transport=httpx.MockTransport(handler))

        path = download_export(DAY, tmp_path / "new_folder", client)

        assert seen["url"].endswith("/p/exports/movie_ids_12_11_2026.json.gz")
        assert path.name == "movie_ids_12_11_2026.json.gz"
        assert path.read_bytes() == b"gzipped bytes"

    def test_a_missing_file_raises(self, tmp_path):
        client = httpx.Client(
            transport=httpx.MockTransport(lambda request: httpx.Response(403))
        )

        with pytest.raises(httpx.HTTPStatusError):
            download_export(DAY, tmp_path, client)

        assert list(tmp_path.iterdir()) == []
