"""Add indexes for tenant-scoped delivery and attempt logs."""

from collections.abc import Sequence

from alembic import op

revision: str = "20261212_06"
down_revision: str | None = "20261212_05"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_deliveries_user_id_created_at", "deliveries", ["user_id", "created_at", "id"]
    )
    op.create_index(
        "ix_deliveries_user_id_status_created_at",
        "deliveries",
        ["user_id", "status", "created_at"],
    )
    op.create_index(
        "ix_delivery_attempts_delivery_id_created_at",
        "delivery_attempts",
        ["delivery_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_delivery_attempts_delivery_id_created_at", table_name="delivery_attempts")
    op.drop_index("ix_deliveries_user_id_status_created_at", table_name="deliveries")
    op.drop_index("ix_deliveries_user_id_created_at", table_name="deliveries")
