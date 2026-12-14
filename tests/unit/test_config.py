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
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "90")
    monkeypatch.setenv("LOGIN_RATE_LIMIT_REQUESTS", "7")
    monkeypatch.setenv("EVENT_RATE_LIMIT_REQUESTS", "80")
    monkeypatch.setenv("DELIVERY_REPLAY_COOLDOWN_SECONDS", "75")
    monkeypatch.setenv("DELIVERY_REPLAY_MAX_PER_DELIVERY", "4")
    monkeypatch.setenv("DELIVERY_REPLAY_TENANT_QUOTA", "25")
    monkeypatch.setenv("DELIVERY_REPLAY_QUOTA_WINDOW_SECONDS", "1800")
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
    assert settings.rate_limit_window_seconds == 90
    assert settings.login_rate_limit_requests == 7
    assert settings.event_rate_limit_requests == 80
    assert settings.delivery_replay_cooldown_seconds == 75
    assert settings.delivery_replay_max_per_delivery == 4
    assert settings.delivery_replay_tenant_quota == 25
    assert settings.delivery_replay_quota_window_seconds == 1800
    assert settings.test_database_url == "postgresql+psycopg://example/test_db"


def test_replay_settings_defaults() -> None:
    settings = Settings(_env_file=None)

    assert settings.delivery_replay_cooldown_seconds == 60
    assert settings.delivery_replay_max_per_delivery == 5
    assert settings.delivery_replay_tenant_quota == 20
    assert settings.delivery_replay_quota_window_seconds == 3600


def test_rate_limit_settings_defaults() -> None:
    settings = Settings(_env_file=None)

    assert settings.rate_limit_window_seconds == 60
    assert settings.login_rate_limit_requests == 10
    assert settings.event_rate_limit_requests == 120
