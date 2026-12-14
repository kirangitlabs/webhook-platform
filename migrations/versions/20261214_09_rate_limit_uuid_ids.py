"""Repair UUID IDs for limiter tables created during early Phase 7 verification."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261214_09"
down_revision: str | None = "20261214_08"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    columns = {
        column["name"]: column
        for column in sa.inspect(op.get_bind()).get_columns("rate_limit_counters")
    }
    if isinstance(columns["id"]["type"], sa.BigInteger):
        op.drop_constraint("pk_rate_limit_counters", "rate_limit_counters", type_="primary")
        op.add_column(
            "rate_limit_counters",
            sa.Column(
                "id_uuid",
                sa.Uuid(),
                nullable=False,
                server_default=sa.text("gen_random_uuid()"),
            ),
        )
        op.drop_column("rate_limit_counters", "id")
        op.alter_column("rate_limit_counters", "id_uuid", new_column_name="id")
        op.alter_column("rate_limit_counters", "id", server_default=None)
        op.create_primary_key("pk_rate_limit_counters", "rate_limit_counters", ["id"])


def downgrade() -> None:
    # Revision 08 defines the intended UUID schema; this repair is a no-op on downgrade.
    pass
