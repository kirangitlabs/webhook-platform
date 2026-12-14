"""Complete the Phase 6a delivery replay schema."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261212_07"
down_revision: str | None = "20261212_06"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_unique_constraint("uq_deliveries_user_id_id", "deliveries", ["user_id", "id"])
    op.create_check_constraint(
        "ck_deliveries_replay_count_last_replayed_consistent",
        "deliveries",
        "(replay_count = 0) = (last_replayed_at IS NULL)",
    )
    op.drop_constraint(
        "fk_delivery_replays_delivery_id_deliveries", "delivery_replays", type_="foreignkey"
    )

    op.alter_column(
        "delivery_replays",
        "created_at",
        new_column_name="requested_at",
        existing_type=sa.DateTime(timezone=True),
        existing_nullable=False,
    )
    op.add_column("delivery_replays", sa.Column("previous_status", sa.String(20)))
    op.add_column("delivery_replays", sa.Column("attempt_base", sa.Integer()))
    op.add_column("delivery_replays", sa.Column("reason", sa.String(255)))
    op.add_column("delivery_replays", sa.Column("idempotency_key", sa.String(255)))
    op.add_column("delivery_replays", sa.Column("source", sa.String(32)))
    op.add_column("delivery_replays", sa.Column("auth_method", sa.String(32)))
    op.add_column("delivery_replays", sa.Column("api_key_id", postgresql.UUID(as_uuid=True)))
    op.execute(
        "UPDATE delivery_replays SET previous_status = 'pending', attempt_base = 0, "
        "reason = 'legacy', source = 'legacy', auth_method = 'unknown'"
    )
    for column in ("previous_status", "attempt_base", "reason", "source", "auth_method"):
        op.alter_column("delivery_replays", column, nullable=False)

    op.create_foreign_key(
        "fk_delivery_replays_tenant_delivery",
        "delivery_replays",
        "deliveries",
        ["user_id", "delivery_id"],
        ["user_id", "id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_delivery_replays_api_key_id_api_keys",
        "delivery_replays",
        "api_keys",
        ["api_key_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_delivery_replays_delivery_id_idempotency_key",
        "delivery_replays",
        ["delivery_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_delivery_replays_delivery_id_idempotency_key", table_name="delivery_replays")
    op.drop_constraint(
        "fk_delivery_replays_api_key_id_api_keys", "delivery_replays", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_delivery_replays_tenant_delivery", "delivery_replays", type_="foreignkey"
    )
    op.create_foreign_key(
        "fk_delivery_replays_delivery_id_deliveries",
        "delivery_replays",
        "deliveries",
        ["delivery_id"],
        ["id"],
        ondelete="CASCADE",
    )
    for column in (
        "api_key_id",
        "auth_method",
        "source",
        "idempotency_key",
        "reason",
        "attempt_base",
        "previous_status",
    ):
        op.drop_column("delivery_replays", column)
    op.alter_column(
        "delivery_replays",
        "requested_at",
        new_column_name="created_at",
        existing_type=sa.DateTime(timezone=True),
        existing_nullable=False,
    )
    op.drop_constraint(
        "ck_deliveries_replay_count_last_replayed_consistent", "deliveries", type_="check"
    )
    op.drop_constraint("uq_deliveries_user_id_id", "deliveries", type_="unique")
