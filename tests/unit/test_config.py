"""Settings loading tests."""

from app.core.config import Settings


def test_settings_load_from_environment(monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://example/db")
    monkeypatch.setenv("REDIS_URL", "redis://example:6379/2")
    monkeypatch.setenv("ENV", "test")
    settings = Settings(_env_file=None)
    assert settings.database_url == "postgresql+psycopg://example/db"
    assert settings.redis_url == "redis://example:6379/2"
    assert settings.env == "test"
