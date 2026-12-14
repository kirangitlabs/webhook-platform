"""Shared HTTP authentication and database dependencies."""

from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.security import decode_access_token
from app.db.session import get_db
from app.models.api_key import ApiKey
from app.models.user import User
from app.services.api_keys import InvalidApiKeyError, authenticate_api_key
from app.services.auth import get_active_user

bearer_scheme = HTTPBearer(auto_error=False)
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def _unauthorized(*, bearer: bool = False) -> HTTPException:
    headers = {"WWW-Authenticate": "Bearer"} if bearer else None
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers=headers,
    )


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Annotated[Session, Depends(get_db)],
) -> User:
    """Decode a bearer JWT and load its active tenant user."""
    if credentials is None:
        raise _unauthorized(bearer=True)
    try:
        claims = decode_access_token(credentials.credentials)
        user_id = UUID(str(claims["sub"]))
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError):
        raise _unauthorized(bearer=True) from None
    user = get_active_user(db, user_id)
    if user is None:
        raise _unauthorized(bearer=True)
    return user


@dataclass(frozen=True)
class ApiKeyIdentity:
    """Authenticated API key and its owning user."""

    user: User
    api_key: ApiKey


@dataclass(frozen=True)
class AuthenticatedIdentity:
    """A user authenticated with exactly one supported credential."""

    user: User
    auth_method: str
    api_key_id: UUID | None = None


def get_api_key_identity(
    raw_key: Annotated[str | None, Depends(api_key_header)],
    db: Annotated[Session, Depends(get_db)],
) -> ApiKeyIdentity:
    """Authenticate the X-API-Key header and return its tenant identity."""
    if raw_key is None:
        raise _unauthorized()
    try:
        user, api_key = authenticate_api_key(db, raw_key)
    except InvalidApiKeyError:
        raise _unauthorized() from None
    return ApiKeyIdentity(user=user, api_key=api_key)


def get_api_key_user(identity: Annotated[ApiKeyIdentity, Depends(get_api_key_identity)]) -> User:
    """Expose the owning user when a route only needs API key authentication."""
    return identity.user


def get_authenticated_identity(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    raw_key: Annotated[str | None, Depends(api_key_header)],
    db: Annotated[Session, Depends(get_db)],
) -> AuthenticatedIdentity:
    """Authenticate one bearer token or API key, rejecting ambiguous credentials first."""
    authorization_supplied = bool(request.headers.get("authorization", "").strip())
    api_key_supplied = bool(raw_key and raw_key.strip())
    if authorization_supplied and api_key_supplied:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide either a bearer token or an API key, not both",
        )

    if credentials is not None:
        try:
            claims = decode_access_token(credentials.credentials)
            user_id = UUID(str(claims["sub"]))
        except (jwt.InvalidTokenError, KeyError, TypeError, ValueError):
            raise _unauthorized(bearer=True) from None
        user = get_active_user(db, user_id)
        if user is None:
            raise _unauthorized(bearer=True)
        return AuthenticatedIdentity(user=user, auth_method="jwt")

    if not api_key_supplied:
        raise _unauthorized(bearer=authorization_supplied)
    try:
        user, api_key = authenticate_api_key(db, raw_key or "")
    except InvalidApiKeyError:
        raise _unauthorized() from None
    return AuthenticatedIdentity(user=user, auth_method="api_key", api_key_id=api_key.id)


__all__ = [
    "AuthenticatedIdentity",
    "get_api_key_identity",
    "get_api_key_user",
    "get_authenticated_identity",
    "get_current_user",
    "get_db",
]
