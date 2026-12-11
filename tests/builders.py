import json
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> dict:
    """A saved, trimmed real TMDB response."""
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def make_payload(**overrides) -> dict:
    """A minimal valid response, for building edge cases by hand."""
    payload = {
        "id": 1,
        "title": "Test Film",
        "status": "Released",
        "runtime": 90,
        "release_date": "2000-01-01",
        "genres": [{"id": 18, "name": "Drama"}],
        "credits": {"cast": [], "crew": []},
        "keywords": {"keywords": []},
        "alternative_titles": {"titles": []},
        "release_dates": {"results": []},
    }
    payload.update(overrides)
    return payload


def cast_credit(person_id: int, order: int, credit_id: str | None = None) -> dict:
    return {
        "id": person_id,
        "name": f"Actor {person_id}",
        "credit_id": credit_id or f"cast-{person_id}-{order}",
        "character": "Someone",
        "order": order,
        "gender": 1,
    }


def crew_credit(person_id: int, job: str, credit_id: str | None = None) -> dict:
    return {
        "id": person_id,
        "name": f"Crew {person_id}",
        "credit_id": credit_id or f"crew-{person_id}-{job}",
        "job": job,
        "department": "Crew",
        "gender": 2,
    }


def gb_release(*entries: dict) -> dict:
    return {"results": [{"iso_3166_1": "GB", "release_dates": list(entries)}]}


def release(date_text: str, release_type: int, certification: str = "15") -> dict:
    return {
        "release_date": f"{date_text}T00:00:00.000Z",
        "type": release_type,
        "certification": certification,
    }
