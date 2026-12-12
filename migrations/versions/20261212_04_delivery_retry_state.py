"""Add PostgreSQL-backed retry scheduling and delivery claim fencing.

Revision ID: 20261212_04
Revises: 20261212_03
Create Date: 2026-12-12

Existing pending and retrying deliveries become immediately eligible. Existing
succeeded deliveries have no scheduled retry. Stop Phase 4 workers before applying
this migration so no old worker can finalize an unfenced in-flight request.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261212_04"
down_revision: str | None = "20261212_03"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "deliveries",
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
    )
    op.add_column(
        "deliveries", sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "deliveries", sa.Column("lease_token", postgresql.UUID(as_uuid=True), nullable=True)
    )
    op.execute(
        sa.text(
            "UPDATE deliveries SET next_attempt_at = "
            "CASE WHEN status = 'succeeded' THEN NULL "
            "ELSE COALESCE(next_attempt_at, created_at, now()) END"
        )
    )
    op.create_check_constraint(
        "ck_deliveries_valid_status",
        "deliveries",
        "status IN ('pending', 'retrying', 'succeeded', 'dead')",
    )
    op.create_check_constraint(
        "ck_deliveries_complete_lease",
        "deliveries",
        "(lease_token IS NULL) = (lease_expires_at IS NULL)",
    )
    op.create_index(
        "ix_deliveries_status_next_attempt_at",
        "deliveries",
        ["status", "next_attempt_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_deliveries_status_next_attempt_at", table_name="deliveries")
    op.drop_constraint("ck_deliveries_complete_lease", "deliveries", type_="check")
    op.drop_constraint("ck_deliveries_valid_status", "deliveries", type_="check")
    op.drop_column("deliveries", "lease_token")
    op.drop_column("deliveries", "lease_expires_at")
    op.drop_column("deliveries", "next_attempt_at")
