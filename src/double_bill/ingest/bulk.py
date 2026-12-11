import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from double_bill.catalogue.models import Film, IngestQueue, Person, RawResponse
from double_bill.ingest.load import store_film
from double_bill.ingest.parse import parse_film, skip_reason
from double_bill.ingest.tmdb import TmdbNotFoundError

Status = IngestQueue.Status
DEFAULT_TARGET = 10_000
DEFAULT_RATE = 15.0
DEFAULT_MAX_FAILURES = 10
ERROR_LENGTH = 500


class MovieSource(Protocol):
    def get_movie(self, tmdb_id: int) -> dict: ...


@dataclass
class BulkResult:
    stored: int = 0
    skipped: Counter = field(default_factory=Counter)
    not_found: int = 0
    failed: int = 0
    stopped_early: str | None = None

    @property
    def processed(self) -> int:
        return self.stored + sum(self.skipped.values()) + self.not_found + self.failed


def popular_stored() -> int:
    """How many films from the popularity list are stored so far."""
    return IngestQueue.objects.filter(
        in_popularity_top=True, status=Status.FETCHED
    ).count()


def _pending():
    return IngestQueue.objects.filter(status=Status.PENDING)


def _next_row(popular_phase: bool) -> IngestQueue | None:
    if popular_phase:
        queryset = _pending().filter(in_popularity_top=True).order_by(
            F("popularity").desc(nulls_last=True), "tmdb_id"
        )
    else:
        queryset = _pending().filter(oscar_nominee=True).order_by("tmdb_id")
    return queryset.first()


def _mark(row: IngestQueue, status: str, **fields) -> None:
    IngestQueue.objects.filter(pk=row.pk).update(
        status=status,
        attempts=F("attempts") + 1,
        updated_at=timezone.now(),
        **fields,
    )


def _process(row: IngestQueue, source: MovieSource, result: BulkResult) -> bool:
    """Fetch and store one film. Returns False if it failed."""
    try:
        payload = source.get_movie(row.tmdb_id)
        if payload.get("id") != row.tmdb_id:
            raise ValueError(f"TMDB returned id {payload.get('id')}")
        reason = skip_reason(payload)
        if reason is not None:
            _mark(row, Status.SKIPPED, skip_reason=reason.value, last_error=None)
            result.skipped[reason.value] += 1
            return True
        store_film(parse_film(payload))
    except TmdbNotFoundError as error:
        _mark(row, Status.NOT_FOUND, last_error=str(error)[:ERROR_LENGTH])
        result.not_found += 1
        return True
    except Exception as error:  # noqa: BLE001 - one bad film must not stop the run
        _mark(
            row,
            Status.FAILED,
            last_error=f"{type(error).__name__}: {error}"[:ERROR_LENGTH],
        )
        result.failed += 1
        return False
    _mark(row, Status.FETCHED, skip_reason=None, last_error=None)
    result.stored += 1
    return True


def fetch_pending(
    source: MovieSource,
    *,
    target: int = DEFAULT_TARGET,
    limit: int | None = None,
    rate: float = DEFAULT_RATE,
    max_failures: int = DEFAULT_MAX_FAILURES,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    progress: Callable[[BulkResult], None] | None = None,
    report_every: int = 250,
) -> BulkResult:
    """Fetch queued films from TMDB and store them.

    Films from the popularity list are taken most popular first, until `target`
    of them are stored. Then any Oscar nominees still waiting are fetched, whatever
    their popularity. Rows that are already done are never fetched again, so the
    job can be stopped and restarted. `limit` caps how many rows one run handles.
    """
    result = BulkResult()
    interval = 1.0 / rate if rate > 0 else 0.0
    last_request: float | None = None
    consecutive_failures = 0
    popular_phase = True

    while limit is None or result.processed < limit:
        if popular_phase and popular_stored() >= target:
            popular_phase = False
        row = _next_row(popular_phase)
        if row is None:
            if popular_phase:
                popular_phase = False
                continue
            break

        if last_request is not None and interval:
            wait = interval - (clock() - last_request)
            if wait > 0:
                sleep(wait)
        last_request = clock()

        consecutive_failures = 0 if _process(row, source, result) else (
            consecutive_failures + 1
        )
        if progress and result.processed % report_every == 0:
            progress(result)
        if consecutive_failures >= max_failures:
            result.stopped_early = (
                f"Stopped after {max_failures} failures in a row. "
                "Check the connection and rerun to resume."
            )
            break
    return result


def reset_failed() -> int:
    """Put failed rows back in the queue so the next run tries them again."""
    return IngestQueue.objects.filter(status=Status.FAILED).update(
        status=Status.PENDING, updated_at=timezone.now()
    )

def prune_ineligible(today: date | None = None) -> Counter:
    """Remove stored films that fail the current eligibility rules.

    The rules are applied to the saved responses, so nothing is fetched. The queue
    row is marked skipped with the reason, and people left with no credits go too.
    """
    removed: Counter = Counter()
    for raw in RawResponse.objects.only("film_id", "payload").iterator():
        reason = skip_reason(raw.payload, today)
        if reason is None:
            continue
        with transaction.atomic():
            Film.objects.filter(pk=raw.film_id).delete()
            IngestQueue.objects.filter(pk=raw.film_id).update(
                status=Status.SKIPPED,
                skip_reason=reason.value,
                updated_at=timezone.now(),
            )
        removed[reason.value] += 1
    Person.objects.filter(cast_credits__isnull=True, crew_credits__isnull=True).delete()
    return removed
