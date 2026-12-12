"""API key issuance, tenant-scoped listing/revocation, and authentication."""

import hashlib
import hmac
import re
import secrets
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.api_key import ApiKey
from app.models.user import User
from app.services.ownership import user_owned

API_KEY_PATTERN = re.compile(r"^whk_([a-f0-9]{12})_([A-Za-z0-9_-]{43})$")


class InvalidApiKeyError(Exception):
    """Raised when an API key is malformed, invalid, or revoked."""


def hash_api_key(raw_key: str) -> str:
    """Return a SHA-256 digest for a high-entropy API key."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def parse_api_key(raw_key: str) -> tuple[str, str] | None:
    """Return a key's prefix and secret when it matches the issued format."""
    match = API_KEY_PATTERN.fullmatch(raw_key)
    if match is None:
        return None
    return match.group(1), match.group(2)


def create_api_key(db: Session, user_id: UUID, name: str) -> tuple[ApiKey, str]:
    """Create a key, storing only its digest and returning the raw value once."""
    for _ in range(10):
        prefix = secrets.token_hex(6)
        if db.scalar(select(ApiKey.id).where(ApiKey.prefix == prefix)) is not None:
            continue
        raw_key = f"whk_{prefix}_{secrets.token_urlsafe(32)}"
        api_key = ApiKey(user_id=user_id, name=name, prefix=prefix, key_hash=hash_api_key(raw_key))
        db.add(api_key)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            if db.scalar(select(ApiKey.id).where(ApiKey.prefix == prefix)) is not None:
                continue
            raise
        db.refresh(api_key)
        return api_key, raw_key
    raise RuntimeError("Could not allocate a unique API key prefix")


def list_api_keys(db: Session, user_id: UUID) -> list[ApiKey]:
    """List API keys owned by exactly one user."""
    statement = user_owned(select(ApiKey).order_by(ApiKey.created_at.desc()), ApiKey, user_id)
    return list(db.scalars(statement).all())


def revoke_api_key(db: Session, user_id: UUID, key_id: UUID) -> bool:
    """Revoke a tenant-owned key; return false for missing or foreign keys."""
    statement = user_owned(select(ApiKey).where(ApiKey.id == key_id), ApiKey, user_id)
    api_key = db.scalar(statement)
    if api_key is None:
        return False
    if api_key.revoked_at is None:
        api_key.revoked_at = datetime.now(UTC)
        db.commit()
    return True


def authenticate_api_key(db: Session, raw_key: str) -> tuple[User, ApiKey]:
    """Authenticate by key prefix and digest, recording use only on success."""
    parsed = parse_api_key(raw_key)
    if parsed is None:
        raise InvalidApiKeyError
    prefix, _secret = parsed
    api_key = db.scalar(select(ApiKey).where(ApiKey.prefix == prefix))
    candidate_hash = hash_api_key(raw_key)
    if (
        api_key is None
        or api_key.revoked_at is not None
        or not hmac.compare_digest(api_key.key_hash, candidate_hash)
    ):
        raise InvalidApiKeyError
    user = db.get(User, api_key.user_id)
    if user is None or not user.is_active:
        raise InvalidApiKeyError
    api_key.last_used_at = datetime.now(UTC)
    db.commit()
    db.refresh(api_key)
    return user, api_key
