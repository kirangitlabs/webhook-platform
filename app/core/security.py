"""Password hashing, JWT handling, and startup secret validation."""

from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import Settings, get_settings

password_hasher = PasswordHasher()
_DUMMY_PASSWORD_HASH = password_hasher.hash("dummy-password-never-used-for-login")
_EXAMPLE_SECRET_KEYS = {
    "change-this-development-secret",
    "replace-with-a-long-random-secret",
}


def validate_secret_key(settings: Settings | None = None) -> None:
    """Reject placeholder or short signing keys in production-like environments."""
    settings = settings or get_settings()
    if settings.env.strip().lower() in {"development", "test"}:
        return
    secret = settings.secret_key.get_secret_value()
    if len(secret) < 32 or secret in _EXAMPLE_SECRET_KEYS:
        raise RuntimeError("SECRET_KEY must be a unique value of at least 32 characters")


def hash_password(password: str) -> str:
    """Hash a password with Argon2id."""
    return password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a password without leaking malformed-hash errors to callers."""
    try:
        return password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError, TypeError, ValueError):
        return False


def needs_password_rehash(password_hash: str) -> bool:
    """Return whether an existing hash uses obsolete Argon2 parameters."""
    try:
        return password_hasher.check_needs_rehash(password_hash)
    except (VerificationError, InvalidHashError, TypeError, ValueError):
        return False


def verify_dummy_password(password: str) -> None:
    """Perform an Argon2 verification for unknown accounts."""
    verify_password(password, _DUMMY_PASSWORD_HASH)


def create_access_token(subject: str, *, now: datetime | None = None) -> str:
    """Create an HS256 bearer token for a user ID."""
    current_time = now or datetime.now(UTC)
    settings = get_settings()
    claims = {
        "sub": subject,
        "iat": current_time,
        "exp": current_time + timedelta(minutes=settings.access_token_expire_minutes),
    }
    return jwt.encode(claims, settings.secret_key.get_secret_value(), algorithm="HS256")


def decode_access_token(token: str) -> dict[str, object]:
    """Decode and validate a bearer token using HS256 only."""
    settings = get_settings()
    claims = jwt.decode(
        token,
        settings.secret_key.get_secret_value(),
        algorithms=["HS256"],
        options={"require": ["exp", "sub"]},
    )
    if not isinstance(claims.get("sub"), str) or not claims["sub"]:
        raise jwt.InvalidTokenError("Token subject is invalid")
    return claims
