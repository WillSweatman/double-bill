from django.core.management.base import BaseCommand

from double_bill.config import load_settings
from double_bill.ingest.bulk import (
    DEFAULT_MAX_FAILURES,
    DEFAULT_RATE,
    DEFAULT_TARGET,
    BulkResult,
    fetch_pending,
    popular_stored,
    reset_failed,
)
from double_bill.ingest.tmdb import TmdbClient


def describe(result: BulkResult) -> str:
    skipped = ", ".join(f"{k} {v}" for k, v in sorted(result.skipped.items()))
    return (
        f"stored {result.stored}, skipped {sum(result.skipped.values())}"
        f"{f' ({skipped})' if skipped else ''}, "
        f"not found {result.not_found}, failed {result.failed}"
    )


class Command(BaseCommand):
    help = (
        "Fetch queued films from TMDB and store them. Safe to stop and rerun: "
        "films that are already done are not fetched again."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit",
            type=int,
            help="Handle at most this many queue rows in this run (for a trial).",
        )
        parser.add_argument(
            "--target",
            type=int,
            default=DEFAULT_TARGET,
            help="Stop the popularity list once this many of its films are stored.",
        )
        parser.add_argument(
            "--rate",
            type=float,
            default=DEFAULT_RATE,
            help="Requests per second (default 15).",
        )
        parser.add_argument(
            "--max-failures",
            type=int,
            default=DEFAULT_MAX_FAILURES,
            help="Stop after this many failures in a row.",
        )
        parser.add_argument(
            "--retry-failed",
            action="store_true",
            help="Put films that failed before back in the queue first.",
        )

    def handle(self, *args, **options):
        if options["retry_failed"]:
            self.stdout.write(f"Re-queued {reset_failed()} failed films.")
        token = load_settings().tmdb_read_access_token
        with TmdbClient(token) as client:
            result = fetch_pending(
                client,
                target=options["target"],
                limit=options["limit"],
                rate=options["rate"],
                max_failures=options["max_failures"],
                progress=lambda r: self.stdout.write(f"  {describe(r)}"),
            )
        self.stdout.write(self.style.SUCCESS(f"Done: {describe(result)}."))
        self.stdout.write(
            f"{popular_stored():,} films from the popularity list are stored "
            f"(target {options['target']:,})."
        )
        if result.stopped_early:
            self.stdout.write(self.style.WARNING(result.stopped_early))
