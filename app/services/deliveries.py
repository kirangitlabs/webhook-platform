"""Tenant-scoped delivery and attempt log reads."""

from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from app.core.redaction import redact_error_message
from app.models.delivery import Delivery
from app.models.delivery_attempt import DeliveryAttempt
from app.models.delivery_replay import DeliveryReplay
from app.models.endpoint import Endpoint
from app.models.event import Event
from app.schemas.delivery import (
    DeliveryAttemptItem,
    DeliveryAttemptsResponse,
    DeliveryDetailItem,
    DeliveryLastAttempt,
    DeliveryListItem,
    DeliveryPage,
)

_CURSOR_TOKEN = re.compile(r"^[A-Za-z0-9_-]{1,512}$")
_DELIVERY_STATUSES = {"pending", "retrying", "succeeded", "dead"}


@dataclass(frozen=True, slots=True)
class DeliveryCursor:
    """A keyset position without tenant or authorization information."""

    created_at: datetime
    delivery_id: UUID


def encode_delivery_cursor(created_at: datetime, delivery_id: UUID) -> str:
    """Encode a canonical cursor preserving the timestamp's microseconds."""
    if created_at.tzinfo is None or created_at.utcoffset() is None:
        raise ValueError("cursor timestamp must be timezone-aware")
    payload = json.dumps(
        {"created_at": created_at.isoformat(timespec="microseconds"), "id": str(delivery_id)},
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii")


def decode_delivery_cursor(token: str) -> DeliveryCursor:
    """Strictly decode a cursor with precisely a timestamp and delivery ID."""
    if not _CURSOR_TOKEN.fullmatch(token):
        raise ValueError("invalid cursor")
    try:
        padded = token + "=" * (-len(token) % 4)
        payload = base64.b64decode(padded, altchars=b"-_", validate=True)
        if base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii") != token:
            raise ValueError("non-canonical cursor")
        document = json.loads(payload)
        if not isinstance(document, dict) or set(document) != {"created_at", "id"}:
            raise ValueError("invalid cursor fields")
        if not isinstance(document["created_at"], str) or not isinstance(document["id"], str):
            raise ValueError("invalid cursor values")
        created_at = datetime.fromisoformat(document["created_at"])
        if created_at.tzinfo is None or created_at.utcoffset() is None:
            raise ValueError("cursor timestamp must be timezone-aware")
        delivery_id = UUID(document["id"])
    except (binascii.Error, json.JSONDecodeError, KeyError, TypeError, UnicodeDecodeError) as exc:
        raise ValueError("invalid cursor") from exc
    return DeliveryCursor(created_at=created_at, delivery_id=delivery_id)


def validate_delivery_filters(
    *,
    statuses: list[str] | None,
    event_type: str | None,
    created_from: datetime | None,
    created_to: datetime | None,
) -> tuple[list[str] | None, str | None]:
    """Validate list filters not fully constrained by FastAPI's scalar parsing."""
    if statuses is not None and any(item not in _DELIVERY_STATUSES for item in statuses):
        raise ValueError("status contains an unsupported delivery status")
    normalized_event_type = event_type.strip() if event_type is not None else None
    if normalized_event_type is not None and not normalized_event_type:
        raise ValueError("event_type must not be empty")
    for value in (created_from, created_to):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("date filters must include a timezone")
    if created_from is not None and created_to is not None and created_from > created_to:
        raise ValueError("created_from must be before or equal to created_to")
    return statuses, normalized_event_type


def build_delivery_list_statement(
    user_id: UUID,
    *,
    statuses: list[str] | None = None,
    endpoint_id: UUID | None = None,
    event_id: UUID | None = None,
    event_type: str | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    cursor: DeliveryCursor | None = None,
):
    """Build the tenant and join-scoped keyset query used by the list endpoint."""
    live_lease = and_(
        Delivery.lease_token.is_not(None),
        Delivery.lease_expires_at > func.now(),
    )
    statement = (
        select(
            Delivery,
            Endpoint.name.label("endpoint_name"),
            Event.event_type.label("event_type"),
            live_lease.label("in_flight"),
            case((live_lease, None), else_=Delivery.next_attempt_at).label("safe_next_attempt_at"),
        )
        .join(
            Endpoint,
            and_(Endpoint.id == Delivery.endpoint_id, Endpoint.user_id == Delivery.user_id),
        )
        .join(Event, and_(Event.id == Delivery.event_id, Event.user_id == Delivery.user_id))
        .where(Delivery.user_id == user_id)
    )
    if statuses:
        statement = statement.where(Delivery.status.in_(statuses))
    if endpoint_id is not None:
        statement = statement.where(Delivery.endpoint_id == endpoint_id)
    if event_id is not None:
        statement = statement.where(Delivery.event_id == event_id)
    if event_type is not None:
        statement = statement.where(Event.event_type == event_type)
    if created_from is not None:
        statement = statement.where(Delivery.created_at >= created_from)
    if created_to is not None:
        statement = statement.where(Delivery.created_at < created_to)
    if cursor is not None:
        statement = statement.where(
            or_(
                Delivery.created_at < cursor.created_at,
                and_(Delivery.created_at == cursor.created_at, Delivery.id < cursor.delivery_id),
            )
        )
    return statement.order_by(Delivery.created_at.desc(), Delivery.id.desc())


def _attempt_stats(
    db: Session, delivery_ids: list[UUID]
) -> dict[UUID, tuple[int, DeliveryLastAttempt]]:
    if not delivery_ids:
        return {}
    ranked_attempts = (
        select(
            DeliveryAttempt.delivery_id.label("delivery_id"),
            DeliveryAttempt.attempt_number.label("attempt_number"),
            DeliveryAttempt.outcome.label("outcome"),
            DeliveryAttempt.response_status_code.label("http_status"),
            DeliveryAttempt.error_category.label("error_category"),
            DeliveryAttempt.completed_at.label("completed_at"),
            func.count().over(partition_by=DeliveryAttempt.delivery_id).label("attempt_count"),
            func.row_number()
            .over(
                partition_by=DeliveryAttempt.delivery_id,
                order_by=DeliveryAttempt.attempt_number.desc(),
            )
            .label("attempt_rank"),
        )
        .where(DeliveryAttempt.delivery_id.in_(delivery_ids))
        .subquery()
    )
    rows = db.execute(select(ranked_attempts).where(ranked_attempts.c.attempt_rank == 1)).all()
    return {
        row.delivery_id: (
            row.attempt_count,
            DeliveryLastAttempt(
                attempt_number=row.attempt_number,
                outcome=row.outcome,
                http_status=row.http_status,
                error_category=row.error_category,
                completed_at=row.completed_at,
            ),
        )
        for row in rows
    }


def list_deliveries(
    db: Session,
    user_id: UUID,
    *,
    statuses: list[str] | None,
    endpoint_id: UUID | None,
    event_id: UUID | None,
    event_type: str | None,
    created_from: datetime | None,
    created_to: datetime | None,
    limit: int,
    cursor: DeliveryCursor | None,
) -> DeliveryPage:
    """Return one tenant-scoped delivery page and its optional next cursor."""
    statement = build_delivery_list_statement(
        user_id,
        statuses=statuses,
        endpoint_id=endpoint_id,
        event_id=event_id,
        event_type=event_type,
        created_from=created_from,
        created_to=created_to,
        cursor=cursor,
    )
    rows = db.execute(statement.limit(limit + 1)).all()
    has_more = len(rows) > limit
    page_rows = rows[:limit]
    stats = _attempt_stats(db, [row.Delivery.id for row in page_rows])
    items = [
        DeliveryListItem(
            id=row.Delivery.id,
            event_id=row.Delivery.event_id,
            event_type=row.event_type,
            endpoint_id=row.Delivery.endpoint_id,
            endpoint_name=row.endpoint_name,
            status=row.Delivery.status,
            attempt_count=stats.get(row.Delivery.id, (0, None))[0],
            replay_count=row.Delivery.replay_count,
            last_attempt=stats.get(row.Delivery.id, (0, None))[1],
            next_attempt_at=row.safe_next_attempt_at,
            created_at=row.Delivery.created_at,
        )
        for row in page_rows
    ]
    next_cursor = (
        encode_delivery_cursor(page_rows[-1].Delivery.created_at, page_rows[-1].Delivery.id)
        if has_more and page_rows
        else None
    )
    return DeliveryPage(items=items, next_cursor=next_cursor)


def _get_visible_delivery(db: Session, user_id: UUID, delivery_id: UUID):
    live_lease = and_(
        Delivery.lease_token.is_not(None),
        Delivery.lease_expires_at > func.now(),
    )
    return db.execute(
        select(
            Delivery,
            Endpoint.name.label("endpoint_name"),
            Event.event_type.label("event_type"),
            live_lease.label("in_flight"),
            case((live_lease, None), else_=Delivery.next_attempt_at).label("safe_next_attempt_at"),
        )
        .join(
            Endpoint,
            and_(Endpoint.id == Delivery.endpoint_id, Endpoint.user_id == Delivery.user_id),
        )
        .join(Event, and_(Event.id == Delivery.event_id, Event.user_id == Delivery.user_id))
        .where(Delivery.id == delivery_id, Delivery.user_id == user_id)
    ).one_or_none()


def get_delivery(db: Session, user_id: UUID, delivery_id: UUID) -> DeliveryDetailItem | None:
    """Return safe detail only when all joined records belong to the caller."""
    row = _get_visible_delivery(db, user_id, delivery_id)
    if row is None:
        return None
    attempt_count, last_attempt = _attempt_stats(db, [delivery_id]).get(delivery_id, (0, None))
    delivery = row.Delivery
    return DeliveryDetailItem(
        id=delivery.id,
        event_id=delivery.event_id,
        event_type=row.event_type,
        endpoint_id=delivery.endpoint_id,
        endpoint_name=row.endpoint_name,
        status=delivery.status,
        attempt_count=attempt_count,
        replay_count=delivery.replay_count,
        last_attempt=last_attempt,
        next_attempt_at=row.safe_next_attempt_at,
        created_at=delivery.created_at,
        updated_at=delivery.updated_at,
        in_flight=row.in_flight,
    )


def list_delivery_attempts(
    db: Session, user_id: UUID, delivery_id: UUID
) -> DeliveryAttemptsResponse | None:
    """Return oldest-first attempt history for a visible tenant-owned delivery."""
    if _get_visible_delivery(db, user_id, delivery_id) is None:
        return None
    replay_bases = db.scalars(
        select(DeliveryReplay.attempt_base).where(DeliveryReplay.delivery_id == delivery_id)
    ).all()
    attempts = db.scalars(
        select(DeliveryAttempt)
        .where(DeliveryAttempt.delivery_id == delivery_id)
        .order_by(DeliveryAttempt.attempt_number.asc())
    ).all()
    return DeliveryAttemptsResponse(
        items=[
            DeliveryAttemptItem(
                attempt_number=attempt.attempt_number,
                replay_generation=sum(base < attempt.attempt_number for base in replay_bases),
                outcome=attempt.outcome,
                http_status=attempt.response_status_code,
                error_category=attempt.error_category,
                error_message=redact_error_message(attempt.error_message),
                started_at=attempt.started_at,
                completed_at=attempt.completed_at,
                duration_ms=attempt.response_duration_ms,
            )
            for attempt in attempts
        ]
    )
