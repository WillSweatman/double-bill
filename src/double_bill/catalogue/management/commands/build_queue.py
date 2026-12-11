from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from double_bill.config import RAW_DATA_DIR
from double_bill.ingest.export import (
    export_date,
    queue_oscar_nominees,
    queue_popular,
    rank,
    read_export,
)
from double_bill.ingest.oscars import FILMS_FILE, read_nominee_films

DEFAULT_LIMIT = 12_000


class Command(BaseCommand):
    help = (
        "Fill the ingest queue from a saved TMDB export and the saved Oscar "
        "nominee list. Reads local files only and fetches nothing."
    )

    def add_arguments(self, parser):
        parser.add_argument("--export", help="Path to a movie_ids_*.json.gz file.")
        parser.add_argument(
            "--oscars", default=str(RAW_DATA_DIR / "oscars" / FILMS_FILE)
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=DEFAULT_LIMIT,
            help="How many of the most popular films to queue (default 12,000).",
        )

    def handle(self, *args, **options):
        export_path = self._export_path(options["export"])
        day = export_date(export_path)

        reading = read_export(export_path)
        self.stdout.write(
            f"{export_path.name}: {reading.total:,} entries, {reading.adult:,} adult, "
            f"{reading.video:,} video, {reading.invalid:,} unreadable, "
            f"{len(reading.rows):,} usable."
        )
        popular = queue_popular(reading.rows, options["limit"], day)
        self.stdout.write(f"Queued the {popular:,} most popular films.")

        oscars_path = Path(options["oscars"])
        if not oscars_path.exists():
            self.stdout.write(
                self.style.WARNING(
                    f"No Oscar file at {oscars_path}. Run fetch_oscars first to add "
                    "the nominees."
                )
            )
            return
        nominees = read_nominee_films(oscars_path)
        popularity = {row.tmdb_id: row.popularity for row in reading.rows}
        top = {row.tmdb_id for row in rank(reading.rows)[: options["limit"]]}
        queue_oscar_nominees(nominees.tmdb_ids, popularity, day)
        extra = len(set(nominees.tmdb_ids) - top)
        self.stdout.write(
            f"Queued {len(nominees.tmdb_ids):,} Oscar-nominated films "
            f"({extra:,} outside the popularity list, "
            f"{nominees.without_tmdb_id} without a TMDB id)."
        )

    def _export_path(self, given: str | None) -> Path:
        if given:
            return Path(given)
        found = sorted((RAW_DATA_DIR / "tmdb").glob("movie_ids_*.json.gz"))
        if not found:
            raise CommandError("No export found in data/raw/tmdb. Pass --export.")
        return found[-1]
