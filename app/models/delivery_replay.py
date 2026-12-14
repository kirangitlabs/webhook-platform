"""Audit records for user-requested delivery replays."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.time import utc_now
from app.db.base import Base

if TYPE_CHECKING:
    from app.models.delivery import Delivery


class DeliveryReplay(Base):
    """One persisted replay request for a tenant-owned delivery."""

    __tablename__ = "delivery_replays"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "delivery_id"],
            ["deliveries.user_id", "deliveries.id"],
            name="fk_delivery_replays_tenant_delivery",
            ondelete="CASCADE",
        ),
        Index("ix_delivery_replays_user_id_created_at", "user_id", "requested_at", "id"),
        Index("ix_delivery_replays_delivery_id_created_at", "delivery_id", "requested_at"),
        Index(
            "ix_delivery_replays_delivery_id_idempotency_key",
            "delivery_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    delivery_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE", name="fk_delivery_replays_user_id_users"),
        nullable=False,
    )
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, server_default="now()"
    )
    previous_status: Mapped[str] = mapped_column(String(20), nullable=False)
    attempt_base: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    auth_method: Mapped[str] = mapped_column(String(32), nullable=False)
    api_key_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "api_keys.id", ondelete="SET NULL", name="fk_delivery_replays_api_key_id_api_keys"
        ),
        nullable=True,
    )

    delivery: Mapped[Delivery] = relationship(back_populates="replays")
