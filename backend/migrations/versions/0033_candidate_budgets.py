from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0033"
down_revision: str | None = "0032"
branch_labels: str | None = None
depends_on: str | None = None

COUNTS = ("folds_planned", "folds_failed", "folds_unconverged")


def upgrade() -> None:
    for name in COUNTS:
        op.add_column(
            "model_candidates",
            sa.Column(name, sa.Integer(), nullable=False, server_default="0"),
        )
    op.add_column("model_candidates", sa.Column("budget_seconds", sa.Float(), nullable=True))
    op.add_column(
        "model_candidates",
        sa.Column("stopped_by_budget", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("model_candidates", "stopped_by_budget")
    op.drop_column("model_candidates", "budget_seconds")
    for name in reversed(COUNTS):
        op.drop_column("model_candidates", name)
