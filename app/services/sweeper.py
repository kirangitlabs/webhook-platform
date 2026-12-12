"""Claim due delivery rows in PostgreSQL and publish them through Celery."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.delivery import Delivery
from app.services.delivery import DELIVERY_LEASE_SECONDS

logger = logging.getLogger(__name__)
DEFAULT_SWEEP_BATCH_SIZE = 100
MAX_SWEEP_BATCH_SIZE = 100


@dataclass(frozen=True, slots=True)
class DeliveryClaim:
    """A persisted claim ready to be sent to a worker."""

    delivery_id: UUID
    lease_token: UUID


def claim_due_deliveries(
    batch_size: int = DEFAULT_SWEEP_BATCH_SIZE,
    *,
    session_factory: Callable[[], Session] | None = None,
) -> list[DeliveryClaim]:
    """Claim a bounded set of due rows using PostgreSQL row locks and DB time."""
    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    limit = min(batch_size, MAX_SWEEP_BATCH_SIZE)
    factory = session_factory or SessionLocal
    with factory() as db:
        database_now = func.now()
        eligible = (
            Delivery.status.in_(("pending", "retrying")),
            or_(Delivery.next_attempt_at.is_(None), Delivery.next_attempt_at <= database_now),
            or_(Delivery.lease_token.is_(None), Delivery.lease_expires_at <= database_now),
        )
        deliveries = db.scalars(
            select(Delivery)
            .where(*eligible)
            .order_by(Delivery.next_attempt_at.asc().nullsfirst(), Delivery.id)
            .limit(limit)
            .with_for_update(of=Delivery, skip_locked=True)
        ).all()

        claims: list[DeliveryClaim] = []
        lease_until = func.now() + text(f"INTERVAL '{DELIVERY_LEASE_SECONDS} seconds'")
        for delivery in deliveries:
            token = uuid4()
            delivery.status = "retrying"
            delivery.lease_token = token
            delivery.lease_expires_at = lease_until
            # Due again when this lease expires if the worker never receives the task.
            delivery.next_attempt_at = lease_until
            delivery.updated_at = func.now()
            claims.append(DeliveryClaim(delivery.id, token))
        db.commit()
    return claims


def sweep_due_deliveries(
    batch_size: int = DEFAULT_SWEEP_BATCH_SIZE,
    *,
    session_factory: Callable[[], Session] | None = None,
    publisher: Callable[[UUID, UUID], None] | None = None,
) -> dict[str, int]:
    """Claim due deliveries, commit, then publish each task independently.

    Publication errors leave the lease in place. Its expiry makes the durable row
    eligible for a later sweep without requiring Redis or Celery retry behavior.
    """
    claims = claim_due_deliveries(batch_size, session_factory=session_factory)
    if publisher is None:
        from app.services.dispatch import enqueue_delivery

        publisher = enqueue_delivery
    dispatched = 0
    failed = 0
    for claim in claims:
        try:
            publisher(claim.delivery_id, claim.lease_token)
        except Exception as exc:
            failed += 1
            logger.warning(
                "delivery_sweep_dispatch_failed delivery_id=%s error_type=%s",
                claim.delivery_id,
                type(exc).__name__,
            )
        else:
            dispatched += 1
    return {"claimed": len(claims), "dispatched": dispatched, "failed": failed}
