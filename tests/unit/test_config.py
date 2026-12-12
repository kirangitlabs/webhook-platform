"""Settings loading tests."""

import base64
import secrets

from app.core.config import Settings


def test_settings_load_from_environment(monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://example/db")
    monkeypatch.setenv("REDIS_URL", "redis://example:6379/2")
    monkeypatch.setenv("ENV", "test")
    encryption_key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")
    monkeypatch.setenv("ENDPOINT_ENCRYPTION_KEY", encryption_key)
    monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_MINUTES", "45")
    monkeypatch.setenv("EVENT_PAYLOAD_MAX_BYTES", "16384")
    monkeypatch.setenv(
        "TEST_DATABASE_URL",
        "postgresql+psycopg://example/test_db",
    )
    settings = Settings(_env_file=None)
    assert settings.database_url == "postgresql+psycopg://example/db"
    assert settings.redis_url == "redis://example:6379/2"
    assert settings.env == "test"
    assert settings.access_token_expire_minutes == 45
    assert settings.event_payload_max_bytes == 16384
    assert settings.test_database_url == "postgresql+psycopg://example/test_db"
