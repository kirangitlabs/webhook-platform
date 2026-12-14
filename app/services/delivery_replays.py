"""Atomic creation of tenant requested delivery replays."""

from __future__ import annotations

import logging
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, literal, select
from sqlalchemy.orm import Session

from app.api.deps import AuthenticatedIdentity
from app.core.config import get_settings
from app.models.delivery import Delivery
from app.models.delivery_attempt import DeliveryAttempt
from app.models.delivery_replay import DeliveryReplay
from app.models.event import Event
from app.models.user import User
from app.schemas.delivery import (
    DeliveryReplayBatchResponse,
    DeliveryReplayItem,
    DeliveryReplayResponse,
)
from app.services.dispatch import enqueue_delivery

logger = logging.getLogger(__name__)


class ReplayError(Exception):
    """A safe replay rejection with an HTTP status and public message."""

    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        self.detail = detail


def normalize_idempotency_key(value: str | None) -> str | None:
    """Trim and validate an optional idempotency key."""
    if value is None:
        return None
    normalized = value.strip()
    if not normalized or len(normalized) > 255:
        raise ReplayError(422, "Idempotency-Key must contain 1 to 255 characters")
    return normalized


def request_delivery_replay(
    db: Session,
    *,
    identity: AuthenticatedIdentity,
    delivery_id: UUID,
    reason: str,
    idempotency_key: str | None,
) -> DeliveryReplayResponse:
    """Accept one delivery through the same atomic batch replay path."""
    result = request_delivery_replays(
        db,
        identity=identity,
        delivery_ids=[delivery_id],
        reason=reason,
        idempotency_key=idempotency_key,
    )
    item = result.items[0]
    if item.status == "rejected":
        code = 404 if item.reason == "Delivery not found" else 409
        if item.reason == "Tenant replay quota has been reached":
            code = 429
        raise ReplayError(code, item.reason or "Replay request rejected")
    return DeliveryReplayResponse(
        replay_id=item.replay_id,
        delivery_id=item.delivery_id,
        status="accepted",
        requested_at=item.requested_at,
        attempt_base=item.attempt_base,
    )


def request_delivery_replays(
    db: Session,
    *,
    identity: AuthenticatedIdentity,
    delivery_ids: list[UUID],
    reason: str,
    idempotency_key: str | None,
) -> DeliveryReplayBatchResponse:
    """Evaluate and persist a set of replay outcomes in one transaction."""
    settings = get_settings()
    key = normalize_idempotency_key(idempotency_key)
    to_enqueue: list[UUID] = []
    items: list[DeliveryReplayItem] = []
    try:
        db.execute(
            select(User.id).where(User.id == identity.user.id).with_for_update()
        ).scalar_one()
        database_now = db.scalar(select(func.clock_timestamp()))
        quota_start = db.scalar(
            select(
                literal(database_now)
                - func.make_interval(
                    0, 0, 0, 0, 0, 0, float(settings.delivery_replay_quota_window_seconds)
                )
            )
        )
        quota_count = int(
            db.scalar(
                select(func.count())
                .select_from(DeliveryReplay)
                .where(
                    DeliveryReplay.user_id == identity.user.id,
                    DeliveryReplay.requested_at >= quota_start,
                )
            )
            or 0
        )
        # Lock all found rows in stable order to keep concurrent batches predictable.
        deliveries = db.scalars(
            select(Delivery)
            .where(Delivery.user_id == identity.user.id, Delivery.id.in_(delivery_ids))
            .order_by(Delivery.id)
            .with_for_update()
        ).all()
        by_id = {delivery.id: delivery for delivery in deliveries}
        new_replays: list[DeliveryReplay] = []
        for delivery_id in delivery_ids:
            delivery = by_id.get(delivery_id)
            if delivery is None:
                items.append(_rejected(delivery_id, "Delivery not found"))
                continue
            existing = None
            if key is not None:
                existing = db.scalar(
                    select(DeliveryReplay).where(
                        DeliveryReplay.delivery_id == delivery_id,
                        DeliveryReplay.user_id == identity.user.id,
                        DeliveryReplay.idempotency_key == key,
                    )
                )
            if existing is not None:
                if existing.reason != reason:
                    items.append(_rejected(delivery_id, "Idempotency-Key reason mismatch"))
                else:
                    items.append(_accepted(existing))
                continue

            rejection = _eligibility_error(delivery, database_now, settings)
            if rejection is None and quota_count >= settings.delivery_replay_tenant_quota:
                rejection = "Tenant replay quota has been reached"
            if rejection is not None:
                items.append(_rejected(delivery_id, rejection))
                continue

            highest_attempt = db.scalar(
                select(func.coalesce(func.max(DeliveryAttempt.attempt_number), 0)).where(
                    DeliveryAttempt.delivery_id == delivery.id
                )
            )
            attempt_base = max(int(highest_attempt or 0), delivery.attempt_base)
            replay = DeliveryReplay(
                id=uuid4(),
                delivery_id=delivery.id,
                user_id=identity.user.id,
                requested_at=database_now,
                previous_status=delivery.status,
                attempt_base=attempt_base,
                reason=reason,
                idempotency_key=key,
                source="api",
                auth_method=identity.auth_method,
                api_key_id=identity.api_key_id if identity.auth_method == "api_key" else None,
            )
            delivery.status = "pending"
            delivery.attempt_base = attempt_base
            delivery.replay_count += 1
            delivery.last_replayed_at = database_now
            delivery.next_attempt_at = database_now
            delivery.lease_token = None
            delivery.lease_expires_at = None
            delivery.updated_at = database_now
            db.add(replay)
            new_replays.append(replay)
            items.append(_accepted(replay))
            to_enqueue.append(delivery_id)
            quota_count += 1
        db.commit()
    except Exception:
        db.rollback()
        raise

    for delivery_id in to_enqueue:
        try:
            enqueue_delivery(delivery_id)
        except Exception as exc:
            logger.warning(
                "delivery_replay_dispatch_failed delivery_id=%s error_type=%s",
                delivery_id,
                type(exc).__name__,
            )
    return DeliveryReplayBatchResponse(items=items)


def request_event_delivery_replays(
    db: Session,
    *,
    identity: AuthenticatedIdentity,
    event_id: UUID,
    reason: str,
    idempotency_key: str | None,
) -> DeliveryReplayBatchResponse:
    """Replay only persisted deliveries originally fanned out for this tenant event."""
    owned = db.scalar(
        select(Event.id).where(Event.id == event_id, Event.user_id == identity.user.id)
    )
    if owned is None:
        raise ReplayError(404, "Event not found")
    delivery_ids = list(
        db.scalars(
            select(Delivery.id)
            .where(Delivery.event_id == event_id, Delivery.user_id == identity.user.id)
            .order_by(Delivery.id)
        ).all()
    )
    return request_delivery_replays(
        db,
        identity=identity,
        delivery_ids=delivery_ids,
        reason=reason,
        idempotency_key=idempotency_key,
    )


def _eligibility_error(delivery: Delivery, now, settings) -> str | None:
    if delivery.status not in {"dead", "succeeded"} or (
        delivery.lease_token is not None
        and delivery.lease_expires_at is not None
        and delivery.lease_expires_at > now
    ):
        return "Delivery is not eligible for replay"
    if delivery.last_replayed_at is not None and now < (
        delivery.last_replayed_at + timedelta(seconds=settings.delivery_replay_cooldown_seconds)
    ):
        return "Delivery replay cooldown has not elapsed"
    if delivery.replay_count >= settings.delivery_replay_max_per_delivery:
        return "Delivery replay limit has been reached"
    return None


def _accepted(replay: DeliveryReplay) -> DeliveryReplayItem:
    return DeliveryReplayItem(
        delivery_id=replay.delivery_id,
        status="accepted",
        replay_id=replay.id,
        requested_at=replay.requested_at,
        attempt_base=replay.attempt_base,
    )


def _rejected(delivery_id: UUID, reason: str) -> DeliveryReplayItem:
    return DeliveryReplayItem(delivery_id=delivery_id, status="rejected", reason=reason)
