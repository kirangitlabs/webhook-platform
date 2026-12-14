"""Persisted delivery work items and their attempt relationship."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.time import utc_now
from app.db.base import Base

if TYPE_CHECKING:
    from app.models.delivery_attempt import DeliveryAttempt
    from app.models.delivery_replay import DeliveryReplay


class Delivery(Base):
    """A single event-to-endpoint work item, initially pending."""

    __tablename__ = "deliveries"
    __table_args__ = (
        UniqueConstraint("event_id", "endpoint_id"),
        UniqueConstraint("user_id", "id", name="uq_deliveries_user_id_id"),
        CheckConstraint(
            "status IN ('pending', 'retrying', 'succeeded', 'dead')", name="valid_status"
        ),
        CheckConstraint(
            "(lease_token IS NULL) = (lease_expires_at IS NULL)", name="complete_lease"
        ),
        CheckConstraint("replay_count >= 0", name="nonnegative_replay_count"),
        CheckConstraint(
            "(replay_count = 0) = (last_replayed_at IS NULL)",
            name="replay_count_last_replayed_consistent",
        ),
        CheckConstraint("attempt_base >= 0", name="nonnegative_attempt_base"),
        Index("ix_deliveries_user_id_status", "user_id", "status"),
        Index("ix_deliveries_status_next_attempt_at", "status", "next_attempt_at"),
        Index("ix_deliveries_user_id_created_at", "user_id", "created_at", "id"),
        Index("ix_deliveries_user_id_status_created_at", "user_id", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("events.id", ondelete="CASCADE", name="fk_deliveries_event_id_events"),
        nullable=False,
    )
    endpoint_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("endpoints.id", ondelete="CASCADE", name="fk_deliveries_endpoint_id_endpoints"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE", name="fk_deliveries_user_id_users"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending", server_default="pending"
    )
    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, server_default="now()"
    )
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    lease_token: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    replay_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    attempt_base: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    last_replayed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, server_default="now()"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
        server_default="now()",
    )
    attempts: Mapped[list[DeliveryAttempt]] = relationship(
        back_populates="delivery",
        cascade="all, delete-orphan",
        order_by="DeliveryAttempt.attempt_number",
    )
    replays: Mapped[list[DeliveryReplay]] = relationship(
        back_populates="delivery",
        cascade="all, delete-orphan",
        order_by="DeliveryReplay.requested_at",
    )
