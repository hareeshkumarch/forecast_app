from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0029"
down_revision: str | None = "0028"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "forecast_runs", sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "forecast_runs",
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("forecast_runs", sa.Column("claim_token", sa.String(length=36), nullable=True))
    op.add_column(
        "forecast_runs", sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.execute("UPDATE forecast_runs SET dispatched_at = created_at WHERE task_id IS NOT NULL")


def downgrade() -> None:
    op.drop_column("forecast_runs", "heartbeat_at")
    op.drop_column("forecast_runs", "claim_token")
    op.drop_column("forecast_runs", "attempt")
    op.drop_column("forecast_runs", "dispatched_at")
