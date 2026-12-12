"""Tenant-scoped endpoint management operations."""

import uuid
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.endpoint_secrets import encrypt_endpoint_secret, generate_endpoint_secret
from app.models.endpoint import Endpoint
from app.services.ownership import user_owned


def create_endpoint(
    db: Session,
    user_id: UUID,
    *,
    url: str,
    name: str | None,
    description: str | None,
    event_types: list[str] | None,
) -> tuple[Endpoint, str]:
    """Persist an endpoint and return its new secret for one-time disclosure."""
    endpoint_id = uuid.uuid4()
    raw_secret = generate_endpoint_secret()
    endpoint = Endpoint(
        id=endpoint_id,
        user_id=user_id,
        url=url,
        name=name,
        description=description,
        event_types=event_types,
        signing_secret_encrypted=encrypt_endpoint_secret(raw_secret, endpoint_id),
    )
    db.add(endpoint)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(endpoint)
    return endpoint, raw_secret


def list_endpoints(db: Session, user_id: UUID) -> list[Endpoint]:
    """List only endpoints owned by the current tenant."""
    statement = user_owned(select(Endpoint).order_by(Endpoint.created_at.desc()), Endpoint, user_id)
    return list(db.scalars(statement).all())


def get_endpoint(db: Session, user_id: UUID, endpoint_id: UUID) -> Endpoint | None:
    """Retrieve an endpoint only when it belongs to the authenticated tenant."""
    statement = user_owned(select(Endpoint).where(Endpoint.id == endpoint_id), Endpoint, user_id)
    return db.scalar(statement)


def update_endpoint(
    db: Session, user_id: UUID, endpoint_id: UUID, updates: dict[str, object]
) -> Endpoint | None:
    """Update only client-editable fields on a tenant-owned endpoint."""
    endpoint = get_endpoint(db, user_id, endpoint_id)
    if endpoint is None:
        return None
    for field, value in updates.items():
        setattr(endpoint, field, value)
    endpoint.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(endpoint)
    return endpoint


def deactivate_endpoint(db: Session, user_id: UUID, endpoint_id: UUID) -> bool:
    """Soft-deactivate an endpoint so existing delivery history stays valid."""
    endpoint = get_endpoint(db, user_id, endpoint_id)
    if endpoint is None:
        return False
    if endpoint.is_active:
        endpoint.is_active = False
        endpoint.updated_at = datetime.now(UTC)
        db.commit()
    return True
