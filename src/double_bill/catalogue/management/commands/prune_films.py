from django.core.management.base import BaseCommand

from double_bill.ingest.bulk import prune_ineligible


class Command(BaseCommand):
    help = (
        "Remove stored films that fail the current eligibility rules (released "
        "feature films only). Uses the saved responses, so nothing is fetched."
    )

    def handle(self, *args, **options):
        removed = prune_ineligible()
        if not removed:
            self.stdout.write("Nothing to remove.")
            return
        detail = ", ".join(f"{r} {n}" for r, n in sorted(removed.items()))
        self.stdout.write(f"Removed {sum(removed.values())} films ({detail}).")