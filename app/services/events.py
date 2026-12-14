"""Event persistence and transactional fan-out to pending deliveries."""

import hashlib
import json
import logging
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.delivery import Delivery
from app.models.endpoint import Endpoint
from app.models.event import Event
from app.services.dispatch import enqueue_delivery
from app.services.ownership import user_owned

logger = logging.getLogger(__name__)


class IdempotencyPayloadMismatch(Exception):
    """An idempotency key was reused for a different event request."""


@dataclass(frozen=True)
class EventIngestionResult:
    """Persisted event summary and whether this request created it."""

    event: Event
    pending_deliveries: int
    created: bool


def _payload_hash(event_type: str, payload: dict[str, object]) -> str:
    canonical = json.dumps(
        {"event_type": event_type, "payload": payload},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _existing_result(
    db: Session, user_id: UUID, event: Event, fingerprint: str
) -> EventIngestionResult:
    if event.payload_hash != fingerprint:
        raise IdempotencyPayloadMismatch
    deliveries_query = user_owned(
        select(func.count()).select_from(Delivery).where(Delivery.event_id == event.id),
        Delivery,
        user_id,
    )
    count = int(db.scalar(deliveries_query) or 0)
    return EventIngestionResult(event=event, pending_deliveries=count, created=False)


def ingest_event(
    db: Session,
    user_id: UUID,
    event_type: str,
    payload: dict[str, object],
    idempotency_key: str | None,
) -> EventIngestionResult:
    """Persist an event and all matching pending deliveries atomically."""
    existing = find_idempotent_event_result(db, user_id, event_type, payload, idempotency_key)
    if existing is not None:
        return existing
    fingerprint = _payload_hash(event_type, payload)

    endpoint_query = user_owned(
        select(Endpoint).where(Endpoint.is_active.is_(True)), Endpoint, user_id
    )
    endpoints = db.scalars(endpoint_query).all()
    matching = [
        endpoint
        for endpoint in endpoints
        if endpoint.event_types is None or event_type in endpoint.event_types
    ]
    event = Event(
        id=uuid4(),
        user_id=user_id,
        event_type=event_type,
        payload=payload,
        idempotency_key=idempotency_key,
        payload_hash=fingerprint,
        status="accepted",
    )
    db.add(event)
    try:
        db.flush()
        deliveries = [
            Delivery(event_id=event.id, endpoint_id=endpoint.id, user_id=user_id, status="pending")
            for endpoint in matching
        ]
        db.add_all(deliveries)
        db.commit()
    except IntegrityError:
        db.rollback()
        if idempotency_key is not None:
            existing_query = user_owned(
                select(Event).where(Event.idempotency_key == idempotency_key), Event, user_id
            )
            existing = db.scalar(existing_query)
            if existing is not None:
                return _existing_result(db, user_id, existing, fingerprint)
        raise
    except Exception:
        db.rollback()
        raise
    db.refresh(event)
    for delivery in deliveries:
        try:
            enqueue_delivery(delivery.id)
        except Exception as exc:
            # The committed row remains pending for later database recovery.
            logger.warning(
                "delivery_enqueue_failed delivery_id=%s error_type=%s",
                delivery.id,
                type(exc).__name__,
            )
    return EventIngestionResult(event=event, pending_deliveries=len(matching), created=True)


def find_idempotent_event_result(
    db: Session,
    user_id: UUID,
    event_type: str,
    payload: dict[str, object],
    idempotency_key: str | None,
) -> EventIngestionResult | None:
    """Return an existing tenant idempotency result without creating a new event."""
    if idempotency_key is None:
        return None
    existing_query = user_owned(
        select(Event).where(Event.idempotency_key == idempotency_key), Event, user_id
    )
    existing = db.scalar(existing_query)
    if existing is None:
        return None
    return _existing_result(db, user_id, existing, _payload_hash(event_type, payload))
