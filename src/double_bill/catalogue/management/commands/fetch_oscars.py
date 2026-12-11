from django.core.management.base import BaseCommand

from double_bill.config import RAW_DATA_DIR
from double_bill.ingest.oscars import download_oscars, read_nominee_films


class Command(BaseCommand):
    help = "Download the Oscar nominee lists from Wikidata into data/raw/oscars."

    def add_arguments(self, parser):
        parser.add_argument("--directory", default=str(RAW_DATA_DIR / "oscars"))

    def handle(self, *args, **options):
        films_path, nominations_path = download_oscars(options["directory"])
        nominees = read_nominee_films(films_path)
        self.stdout.write(f"Saved {films_path} and {nominations_path}")
        self.stdout.write(
            f"{len(nominees.tmdb_ids)} nominated films with a TMDB id, "
            f"{nominees.without_tmdb_id} without one."
        )
