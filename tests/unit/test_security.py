"""Password, token, and startup security tests."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import app.core.security as security
import jwt
import pytest
from app.core.config import Settings
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    needs_password_rehash,
    validate_secret_key,
    verify_password,
)
from app.main import create_app
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError
from fastapi.testclient import TestClient
from pydantic import SecretStr


def test_password_hashing_and_verification() -> None:
    password = "correct horse battery staple"
    password_hash = hash_password(password)
    assert password_hash != password
    assert verify_password(password, password_hash)
    assert not verify_password("wrong password", password_hash)


def test_password_rehash_requirement() -> None:
    old_hasher = PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1)
    assert needs_password_rehash(old_hasher.hash("valid password"))
    assert not needs_password_rehash(hash_password("valid password"))


def test_password_verification_handles_invalid_hash(monkeypatch) -> None:
    class BrokenHasher:
        def verify(self, *_args, **_kwargs):
            raise InvalidHashError

    monkeypatch.setattr(security, "password_hasher", BrokenHasher())
    assert not security.verify_password("password", "not-a-hash")


def test_create_and_decode_access_token() -> None:
    issued_at = datetime.now(UTC)
    token = create_access_token("00000000-0000-0000-0000-000000000001", now=issued_at)
    claims = decode_access_token(token)
    assert claims["sub"] == "00000000-0000-0000-0000-000000000001"
    assert "iat" in claims
    assert "exp" in claims


@pytest.mark.parametrize(
    "token_factory",
    [
        lambda secret, now: jwt.encode(
            {"sub": "user", "exp": now - timedelta(minutes=1)}, secret, algorithm="HS256"
        ),
        lambda secret, now: jwt.encode(
            {"sub": "user", "exp": now + timedelta(minutes=1)},
            "wrong-secret-with-at-least-thirty-two-characters",
            algorithm="HS256",
        ),
        lambda secret, now: jwt.encode(
            {"sub": "user", "exp": now + timedelta(minutes=1)},
            f"{secret}{'x' * 20}",
            algorithm="HS384",
        ),
        lambda secret, now: jwt.encode(
            {"exp": now + timedelta(minutes=1)}, secret, algorithm="HS256"
        ),
        lambda _secret, _now: "not.a.jwt",
    ],
)
def test_invalid_access_tokens_are_rejected(token_factory) -> None:
    from app.core.config import get_settings

    secret = get_settings().secret_key.get_secret_value()
    now = datetime.now(UTC)
    token = token_factory(secret, now)
    with pytest.raises(jwt.InvalidTokenError):
        decode_access_token(token)


def test_tampered_access_token_is_rejected() -> None:
    token = create_access_token("user-id")
    tampered = f"{token[:-1]}{'a' if token[-1] != 'a' else 'b'}"
    with pytest.raises(jwt.InvalidTokenError):
        decode_access_token(tampered)


@pytest.mark.parametrize(
    "secret",
    ["too-short", "replace-with-a-long-random-secret"],
)
def test_production_secret_rejects_weak_or_example_values(secret: str) -> None:
    settings = Settings(env="production", secret_key=SecretStr(secret))
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        validate_secret_key(settings)


def test_startup_rejects_weak_production_secret() -> None:
    weak_settings = Settings(env="production", secret_key=SecretStr("short"))
    with patch("app.main.get_settings", return_value=weak_settings):
        with pytest.raises(RuntimeError, match="SECRET_KEY"), TestClient(create_app()):
            pass


def test_startup_rejects_example_production_secret() -> None:
    example_settings = Settings(
        env="production",
        secret_key=SecretStr("replace-with-a-long-random-secret"),
    )
    with patch("app.main.get_settings", return_value=example_settings):
        with pytest.raises(RuntimeError, match="SECRET_KEY"), TestClient(create_app()):
            pass


def test_development_allows_example_secret() -> None:
    validate_secret_key(Settings(env="development", secret_key=SecretStr("short")))
