"""Environment-backed application settings."""

from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+psycopg://webhook:webhook@localhost:5432/webhook"
    redis_url: str = "redis://localhost:6379/0"
    secret_key: SecretStr = SecretStr("change-this-development-secret")
    env: str = "development"
    access_token_expire_minutes: int = Field(default=30, ge=1)
    test_database_url: str | None = None
    log_level: str = "INFO"
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    celery_timezone: str = "UTC"
    database_pool_size: int = 5
    database_max_overflow: int = 10


@lru_cache
def get_settings() -> Settings:
    """Return the cached settings instance."""
    return Settings()
