import json
import re
import ssl
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

import httpx
import truststore
from django.db import transaction

from double_bill.catalogue.models import Film, OscarNomination

SPARQL_URL = "https://query.wikidata.org/sparql"
USER_AGENT = "double-bill-film-ml/0.1 (personal learning project)"
FILMS_FILE = "oscar_films.json"
NOMINATIONS_FILE = "oscar_nominations.json"

Category = OscarNomination.Category

# Wikidata ids of the Academy Award categories we track. Cinematography has
# separate black-and-white and colour awards from 1939 to 1966, all mapped to one.
CATEGORY_BY_AWARD = {
    "Q102427": Category.PICTURE,
    "Q103360": Category.DIRECTOR,
    "Q103916": Category.ACTOR,
    "Q103618": Category.ACTRESS,
    "Q106291": Category.SUPPORTING_ACTOR,
    "Q106301": Category.SUPPORTING_ACTRESS,
    "Q41417": Category.ORIGINAL_SCREENPLAY,
    "Q107258": Category.ADAPTED_SCREENPLAY,
    "Q131520": Category.CINEMATOGRAPHY,
    "Q21995139": Category.CINEMATOGRAPHY,
    "Q21995136": Category.CINEMATOGRAPHY,
    "Q22117120": Category.WRITING,
}
AWARD_VALUES = " ".join(f"wd:{award}" for award in CATEGORY_BY_AWARD)

# One row per film that was nominated or won, with people excluded: Wikidata also
# records these awards directly on the actors and directors themselves.
FILMS_QUERY = f"""
SELECT ?film (SAMPLE(?l) AS ?filmLabel) (SAMPLE(?t) AS ?tmdb) (MIN(?y) AS ?year)
       (GROUP_CONCAT(DISTINCT STRAFTER(STR(?award), "entity/"); separator=",")
        AS ?awards) WHERE {{
  VALUES ?award {{ {AWARD_VALUES} }}
  {{ ?film wdt:P166 ?award . }}
  UNION {{ ?film wdt:P1411 ?award . }}
  UNION {{ ?p p:P166 ?st . ?st ps:P166 ?award ; pq:P1686 ?film . }}
  UNION {{ ?p p:P1411 ?st2 . ?st2 ps:P1411 ?award ; pq:P1686 ?film . }}
  FILTER NOT EXISTS {{ ?film wdt:P31 wd:Q5 . }}
  OPTIONAL {{ ?film wdt:P4947 ?t . }}
  OPTIONAL {{ ?film wdt:P577 ?date . BIND(YEAR(?date) AS ?y) }}
  OPTIONAL {{ ?film rdfs:label ?l . FILTER(LANG(?l) = "en") }}
}}
GROUP BY ?film
"""

# One row per nomination or win, with the ceremony date and the nominated person.
def nominations_query(award: str) -> str:
    return f"""
SELECT ?award ?kind ?film ?tmdb ?personLabel ?when WHERE {{
  VALUES ?award {{ wd:{award} }}
  {{
    {{ ?film p:P166 ?st . ?st ps:P166 ?award . BIND("win" AS ?kind) }}
    UNION {{ ?film p:P1411 ?st . ?st ps:P1411 ?award . BIND("nom" AS ?kind) }}
  }}
  UNION
  {{
    {{ ?person p:P166 ?st . ?st ps:P166 ?award ; pq:P1686 ?film .
       BIND("win" AS ?kind) }}
    UNION {{ ?person p:P1411 ?st . ?st ps:P1411 ?award ; pq:P1686 ?film .
             BIND("nom" AS ?kind) }}
  }}
  FILTER NOT EXISTS {{ ?film wdt:P31 wd:Q5 . }}
  OPTIONAL {{ ?st pq:P585 ?when . }}
  OPTIONAL {{ ?film wdt:P4947 ?tmdb . }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
}}
"""

UNLABELLED = re.compile(r"^Q\d+$")


@dataclass(frozen=True)
class NomineeFilms:
    tmdb_ids: list[int]
    without_tmdb_id: int


@dataclass(frozen=True)
class NominationRecord:
    tmdb_id: int
    category: str
    ceremony_year: int | None
    won: bool
    nominee: str


def _bindings(path: Path | str) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data["results"]["bindings"]


def _value(row: dict, key: str) -> str | None:
    cell = row.get(key)
    return cell.get("value") if isinstance(cell, dict) else None


def _tmdb_id(row: dict) -> int | None:
    value = _value(row, "tmdb")
    return int(value) if value and value.isdigit() else None


def _award_id(uri: str) -> str:
    return uri.rsplit("/", 1)[-1]


def read_nominee_films(path: Path | str) -> NomineeFilms:
    """The TMDB ids of every film nominated or winning in a tracked category."""
    ids: set[int] = set()
    missing = 0
    for row in _bindings(path):
        tmdb_id = _tmdb_id(row)
        if tmdb_id is None:
            missing += 1
        else:
            ids.add(tmdb_id)
    return NomineeFilms(sorted(ids), missing)


def parse_nominations(path: Path | str) -> list[NominationRecord]:
    """Turn the raw Wikidata rows into one record per nomination.

    A winner appears as both a win and a nomination, and the same nomination can
    appear once with the nominee's name and once without. So rows are grouped by
    film, category and ceremony year, and the nameless rows are dropped when named
    ones exist. A nomination counts as won if any of its rows is a win. The same
    nominee for the same film and category is one nomination, so a copy with no
    year, or listed under two years, is merged and keeps the latest year. Best
    Picture goes to the film, so it never has a nominee.
    """
    groups: dict[tuple, dict[str, bool]] = defaultdict(dict)
    for row in _bindings(path):
        award = _award_id(_value(row, "award") or "")
        tmdb_id = _tmdb_id(row)
        if award not in CATEGORY_BY_AWARD or tmdb_id is None:
            continue
        category = CATEGORY_BY_AWARD[award]
        name = (_value(row, "personLabel") or "").strip()
        if category == Category.PICTURE or UNLABELLED.match(name):
            name = ""
        when = (_value(row, "when") or "")[:4]
        year = int(when) if when.isdigit() else None
        nominees = groups[(tmdb_id, category, year)]
        nominees[name] = nominees.get(name, False) or _value(row, "kind") == "win"

    merged: dict[tuple, NominationRecord] = {}
    for (tmdb_id, category, year), nominees in groups.items():
        if any(nominees):
            nominees = {name: won for name, won in nominees.items() if name}
        for name, won in nominees.items():
            key = (tmdb_id, category, name)
            earlier = merged.get(key)
            if earlier is not None:
                # The same nomination listed under two years, or with no year.
                year = max(filter(None, (earlier.ceremony_year, year)), default=None)
                won = won or earlier.won
            merged[key] = NominationRecord(tmdb_id, category, year, won, name)
    return sorted(
        merged.values(),
        key=lambda r: (r.tmdb_id, r.category, r.ceremony_year or 0, r.nominee),
    )


def store_nominations(records: list[NominationRecord]) -> tuple[int, int]:
    """Store nominations for films already in the database.

    Returns (stored, skipped), where skipped counts records for films that were
    not stored, for example because they were skipped as not feature films.
    """
    ids = {r.tmdb_id for r in records}
    present = set(
        Film.objects.filter(tmdb_id__in=ids).values_list("tmdb_id", flat=True)
    )
    wanted = [r for r in records if r.tmdb_id in present]
    with transaction.atomic():
        OscarNomination.objects.filter(film_id__in=present).delete()
        OscarNomination.objects.bulk_create(
            [
                OscarNomination(
                    film_id=r.tmdb_id,
                    category=r.category,
                    ceremony_year=r.ceremony_year,
                    won=r.won,
                    nominee=r.nominee,
                )
                for r in wanted
            ]
        )
    return len(wanted), len(records) - len(wanted)



def _wait_seconds(response: httpx.Response, attempt: int) -> float:
    retry_after = response.headers.get("Retry-After", "")
    return float(retry_after) if retry_after.isdigit() else 5.0 * attempt


def _run_query(
    client: httpx.Client, query: str, sleep=time.sleep, attempts: int = 5
) -> list[dict]:
    """Run one SPARQL query, waiting out rate limits and temporary server errors."""
    url = f"{SPARQL_URL}?{urlencode({'format': 'json', 'query': query})}"
    headers = {"User-Agent": USER_AGENT, "Accept": "application/sparql-results+json"}
    for attempt in range(1, attempts + 1):
        response = client.get(url, headers=headers)
        retryable = response.status_code == 429 or response.status_code >= 500
        if retryable and attempt < attempts:
            sleep(_wait_seconds(response, attempt))
            continue
        response.raise_for_status()
        return json.loads(response.content)["results"]["bindings"]
    raise AssertionError("unreachable")


def download_oscars(
    directory: Path | str,
    client: httpx.Client | None = None,
    sleep=time.sleep,
    pause: float = 3.0,
) -> tuple[Path, Path]:
    """Query Wikidata and save the film list and the nominations in `directory`.

    The nominations are fetched one award at a time, because one query for all
    of them can exceed Wikidata's time limit. `pause` seconds are left between
    queries to stay inside its rate limit.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    own_client = client is None
    client = client or httpx.Client(
        timeout=180.0, verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    )
    try:
        films = _run_query(client, FILMS_QUERY, sleep)
        nominations: list[dict] = []
        for award in CATEGORY_BY_AWARD:
            if pause:
                sleep(pause)
            nominations += _run_query(client, nominations_query(award), sleep)
    finally:
        if own_client:
            client.close()

    paths = []
    for name, bindings in ((FILMS_FILE, films), (NOMINATIONS_FILE, nominations)):
        path = directory / name
        path.write_text(
            json.dumps({"results": {"bindings": bindings}}), encoding="utf-8"
        )
        paths.append(path)
    return paths[0], paths[1]