"""Registration and login business logic."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import (
    hash_password,
    needs_password_rehash,
    verify_dummy_password,
    verify_password,
)
from app.models.user import User, utc_now


class DuplicateEmailError(Exception):
    """Raised when an email address is already registered."""


class InvalidCredentialsError(Exception):
    """Raised for any login failure, with no account-enumeration detail."""


def register_user(db: Session, email: str, password: str) -> User:
    """Create a user with a normalized email and Argon2 password hash."""
    normalized_email = email.strip().lower()
    user = User(email=normalized_email, password_hash=hash_password(password))
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if db.scalar(select(User.id).where(User.email == normalized_email)) is not None:
            raise DuplicateEmailError from exc
        raise
    db.refresh(user)
    return user


def login_user(db: Session, email: str, password: str) -> User:
    """Verify credentials and upgrade the password hash when needed."""
    normalized_email = email.strip().lower()
    user = db.scalar(select(User).where(User.email == normalized_email))
    if user is None:
        verify_dummy_password(password)
        raise InvalidCredentialsError
    if not verify_password(password, user.password_hash) or not user.is_active:
        raise InvalidCredentialsError
    if needs_password_rehash(user.password_hash):
        user.password_hash = hash_password(password)
        user.updated_at = utc_now()
        db.commit()
        db.refresh(user)
    return user


def get_active_user(db: Session, user_id: UUID) -> User | None:
    """Load a user for authentication, rejecting inactive accounts."""
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        return None
    return user
