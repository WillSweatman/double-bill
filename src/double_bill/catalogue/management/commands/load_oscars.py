from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from double_bill.config import RAW_DATA_DIR
from double_bill.ingest.oscars import (
    NOMINATIONS_FILE,
    parse_nominations,
    store_nominations,
)


class Command(BaseCommand):
    help = (
        "Store the saved Oscar nominations on the films that earned them. "
        "Run fetch_oscars first, and fetch the films before this. Safe to repeat."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--file", default=str(RAW_DATA_DIR / "oscars" / NOMINATIONS_FILE)
        )

    def handle(self, *args, **options):
        path = Path(options["file"])
        if not path.exists():
            raise CommandError(f"No nominations file at {path}. Run fetch_oscars.")
        records = parse_nominations(path)
        stored, skipped = store_nominations(records)
        wins = sum(1 for r in records if r.won)
        self.stdout.write(
            f"Read {len(records):,} nominations ({wins:,} wins). "
            f"Stored {stored:,}; {skipped:,} belong to films that are not in the "
            "database (for example shorts skipped as not feature films)."
        )
