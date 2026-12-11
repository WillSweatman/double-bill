import pytest

from double_bill import config


def test_load_settings_reads_environment(monkeypatch):
    monkeypatch.setattr(config, "load_dotenv", lambda *_: None)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost/db")
    monkeypatch.setenv("TMDB_READ_ACCESS_TOKEN", "token")

    settings = config.load_settings()

    assert settings.database_url == "postgresql+psycopg://u:p@localhost/db"
    assert settings.tmdb_read_access_token == "token"


def test_load_settings_reports_missing_variable(monkeypatch):
    monkeypatch.setattr(config, "load_dotenv", lambda *_: None)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("TMDB_READ_ACCESS_TOKEN", "token")

    with pytest.raises(config.MissingSettingError, match="DATABASE_URL"):
        config.load_settings()
