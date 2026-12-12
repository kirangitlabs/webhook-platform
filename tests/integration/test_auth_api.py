"""PostgreSQL-backed account and JWT route tests."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from app.core.config import get_settings
from app.core.security import needs_password_rehash
from app.models.user import User
from argon2 import PasswordHasher

from tests.integration.helpers import create_authenticated_user


def test_register_duplicate_email_validation_and_normalization(db_client, db_session) -> None:
    password = "correct-horse-battery"
    first = db_client.post(
        "/v1/auth/register", json={"email": "Owner@Example.com", "password": password}
    )
    assert first.status_code == 201
    assert first.json()["email"] == "owner@example.com"
    assert "password_hash" not in first.json()
    stored_user = db_session.get(User, UUID(first.json()["id"]))
    assert stored_user is not None
    assert stored_user.password_hash != password
    assert stored_user.password_hash.startswith("$argon2id$")

    duplicate = db_client.post(
        "/v1/auth/register", json={"email": "OWNER@example.com", "password": password}
    )
    assert duplicate.status_code == 409

    assert (
        db_client.post(
            "/v1/auth/register", json={"email": "not-an-email", "password": password}
        ).status_code
        == 422
    )
    assert (
        db_client.post(
            "/v1/auth/register", json={"email": "valid@example.com", "password": "short"}
        ).status_code
        == 422
    )


def test_login_generic_failures_inactive_users_and_me(db_client, db_session) -> None:
    user_id, token = create_authenticated_user(db_client, "member@example.com")
    headers = {"Authorization": f"Bearer {token}"}
    profile = db_client.get("/v1/auth/me", headers=headers)
    assert profile.status_code == 200
    assert profile.json() == {"id": user_id, "email": "member@example.com"}

    token_response = db_client.post(
        "/v1/auth/login",
        json={"email": "member@example.com", "password": "integration-password-123"},
    )
    assert token_response.json()["token_type"] == "bearer"
    assert token_response.json()["expires_in"] == 30 * 60

    missing = db_client.get("/v1/auth/me")
    assert missing.status_code == 401
    assert missing.headers["www-authenticate"] == "Bearer"
    invalid = db_client.get("/v1/auth/me", headers={"Authorization": "Bearer invalid"})
    assert invalid.status_code == 401
    assert invalid.headers["www-authenticate"] == "Bearer"

    unknown = db_client.post(
        "/v1/auth/login", json={"email": "missing@example.com", "password": "wrong-password"}
    )
    wrong_password = db_client.post(
        "/v1/auth/login", json={"email": "member@example.com", "password": "wrong-password"}
    )
    assert unknown.status_code == wrong_password.status_code == 401
    assert unknown.json() == wrong_password.json()
    assert (
        unknown.headers["www-authenticate"]
        == wrong_password.headers["www-authenticate"]
        == "Bearer"
    )

    user = db_session.get(User, UUID(user_id))
    assert user is not None
    user.is_active = False
    db_session.commit()
    inactive_login = db_client.post(
        "/v1/auth/login",
        json={"email": "member@example.com", "password": "integration-password-123"},
    )
    assert inactive_login.status_code == 401
    inactive_me = db_client.get("/v1/auth/me", headers=headers)
    assert inactive_me.status_code == 401


def test_password_hash_is_rehashed_after_successful_login(db_client, db_session) -> None:
    user_id, _ = create_authenticated_user(db_client, "rehash@example.com")
    user = db_session.get(User, UUID(user_id))
    assert user is not None
    old_hash = PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1).hash(
        "integration-password-123"
    )
    user.password_hash = old_hash
    db_session.commit()
    assert needs_password_rehash(user.password_hash)

    response = db_client.post(
        "/v1/auth/login",
        json={"email": "rehash@example.com", "password": "integration-password-123"},
    )
    assert response.status_code == 200
    db_session.expire(user)
    assert not needs_password_rehash(user.password_hash)


def test_jwt_claims_and_expiry(db_client) -> None:
    user_id, token = create_authenticated_user(db_client, "claims@example.com")
    secret = get_settings().secret_key.get_secret_value()
    claims = jwt.decode(token, secret, algorithms=["HS256"])
    assert claims["sub"] == user_id
    assert "iat" in claims and "exp" in claims

    expired = jwt.encode(
        {
            "sub": user_id,
            "iat": datetime.now(UTC) - timedelta(minutes=2),
            "exp": datetime.now(UTC) - timedelta(minutes=1),
        },
        secret,
        algorithm="HS256",
    )
    response = db_client.get("/v1/auth/me", headers={"Authorization": f"Bearer {expired}"})
    assert response.status_code == 401
