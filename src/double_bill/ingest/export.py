import gzip
import json
import re
import ssl
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import httpx
import truststore
from django.db import transaction

from double_bill.catalogue.models import IngestQueue

EXPORT_URL = "https://files.tmdb.org/p/exports/{name}"
EXPORT_NAME = re.compile(r"movie_ids_(\d{2})_(\d{2})_(\d{4})\.json(?:\.gz)?$")
BATCH_SIZE = 2000


@dataclass(frozen=True)
class ExportRow:
    tmdb_id: int
    popularity: float


@dataclass(frozen=True)
class ExportReading:
    rows: list[ExportRow]
    total: int
    adult: int
    video: int
    invalid: int


def export_name(day: date) -> str:
    return f"movie_ids_{day:%m_%d_%Y}.json.gz"


def export_date(path: Path | str) -> date:
    """The date in an export's file name, which is when TMDB made the file."""
    match = EXPORT_NAME.search(Path(path).name)
    if match is None:
        raise ValueError(f"Not a TMDB movie export file name: {Path(path).name}")
    month, day, year = (int(part) for part in match.groups())
    return date(year, month, day)


def read_export(path: Path | str) -> ExportReading:
    """Read an export, dropping adult and video entries.

    The file is untrusted, so every line is checked and bad lines are counted
    and skipped, not allowed to stop the run.
    """
    rows: list[ExportRow] = []
    total = adult = video = invalid = 0
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            total += 1
            try:
                record = json.loads(line)
                tmdb_id = record["id"]
                popularity = float(record.get("popularity") or 0)
                if not isinstance(tmdb_id, int) or isinstance(tmdb_id, bool):
                    raise ValueError("id is not an integer")
            except (ValueError, KeyError, TypeError):
                invalid += 1
                continue
            if record.get("adult"):
                adult += 1
            elif record.get("video"):
                video += 1
            else:
                rows.append(ExportRow(tmdb_id, popularity))
    return ExportReading(rows, total, adult, video, invalid)


def rank(rows: Iterable[ExportRow]) -> list[ExportRow]:
    """Most popular first. Ties are broken by id so reruns pick the same films."""
    return sorted(rows, key=lambda row: (-row.popularity, row.tmdb_id))


def _batches(items: list, size: int = BATCH_SIZE):
    for start in range(0, len(items), size):
        yield items[start : start + size]


def queue_popular(rows: Iterable[ExportRow], limit: int, day: date) -> int:
    """Queue the top `limit` films by popularity.

    Existing queue rows keep their fetch status, so rerunning never resets work
    that has already been done.
    """
    selected = rank(rows)[:limit]
    with transaction.atomic():
        for batch in _batches(selected):
            IngestQueue.objects.bulk_create(
                [
                    IngestQueue(
                        tmdb_id=row.tmdb_id,
                        popularity=row.popularity,
                        in_popularity_top=True,
                        export_date=day,
                    )
                    for row in batch
                ],
                update_conflicts=True,
                unique_fields=["tmdb_id"],
                update_fields=["popularity", "in_popularity_top", "export_date"],
            )
    return len(selected)


def queue_oscar_nominees(
    tmdb_ids: Iterable[int], popularity: dict[int, float], day: date
) -> int:
    """Queue Oscar-nominated films, whether or not they are popular."""
    ids = sorted(set(tmdb_ids))
    with transaction.atomic():
        for batch in _batches(ids):
            IngestQueue.objects.bulk_create(
                [
                    IngestQueue(
                        tmdb_id=tmdb_id,
                        popularity=popularity.get(tmdb_id),
                        oscar_nominee=True,
                        export_date=day,
                    )
                    for tmdb_id in batch
                ],
                update_conflicts=True,
                unique_fields=["tmdb_id"],
                update_fields=["oscar_nominee", "export_date"],
            )
    return len(ids)


def download_export(
    day: date, directory: Path | str, client: httpx.Client | None = None
) -> Path:
    """Download one day's export into `directory`, which should be empty."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    name = export_name(day)
    own_client = client is None
    client = client or httpx.Client(
        timeout=120.0, verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    )
    try:
        response = client.get(EXPORT_URL.format(name=name))
        response.raise_for_status()
        target = directory / name
        target.write_bytes(response.content)
        return target
    finally:
        if own_client:
            client.close()
