import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAW_DATA_DIR = PROJECT_ROOT / "data" / "raw"
PROCESSED_DATA_DIR = PROJECT_ROOT / "data" / "processed"


class MissingSettingError(RuntimeError):
    """Raised when a required environment variable is not set."""


def _require(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise MissingSettingError(
            f"Environment variable {name} is not set. Add it to your .env file."
        )
    return value


@dataclass(frozen=True)
class Settings:
    database_url: str
    tmdb_read_access_token: str


def load_settings() -> Settings:
    """Load settings from the environment, reading .env if present."""
    load_dotenv(PROJECT_ROOT / ".env")
    return Settings(
        database_url=_require("DATABASE_URL"),
        tmdb_read_access_token=_require("TMDB_READ_ACCESS_TOKEN"),
    )
