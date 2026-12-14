"""Add delivery replay audit records and replay state."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261212_05"
down_revision: str | None = "20261212_04"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "deliveries",
        sa.Column("replay_count", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "deliveries",
        sa.Column("attempt_base", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column("deliveries", sa.Column("last_replayed_at", sa.DateTime(timezone=True)))
    op.create_check_constraint(
        "ck_deliveries_nonnegative_replay_count", "deliveries", "replay_count >= 0"
    )
    op.create_check_constraint(
        "ck_deliveries_nonnegative_attempt_base", "deliveries", "attempt_base >= 0"
    )
    op.create_table(
        "delivery_replays",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("delivery_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["delivery_id"],
            ["deliveries.id"],
            name="fk_delivery_replays_delivery_id_deliveries",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_delivery_replays_user_id_users", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_delivery_replays"),
    )
    op.create_index(
        "ix_delivery_replays_user_id_created_at",
        "delivery_replays",
        ["user_id", "created_at", "id"],
    )
    op.create_index(
        "ix_delivery_replays_delivery_id_created_at",
        "delivery_replays",
        ["delivery_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_delivery_replays_delivery_id_created_at", table_name="delivery_replays")
    op.drop_index("ix_delivery_replays_user_id_created_at", table_name="delivery_replays")
    op.drop_table("delivery_replays")
    op.drop_constraint("ck_deliveries_nonnegative_attempt_base", "deliveries", type_="check")
    op.drop_constraint("ck_deliveries_nonnegative_replay_count", "deliveries", type_="check")
    op.drop_column("deliveries", "last_replayed_at")
    op.drop_column("deliveries", "attempt_base")
    op.drop_column("deliveries", "replay_count")
