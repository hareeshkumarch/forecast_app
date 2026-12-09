from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0035"
down_revision: str | None = "0034"
branch_labels: str | None = None
depends_on: str | None = None

JSON_TYPE = sa.JSON().with_variant(JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "forecast_batches",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "dataset_id",
            sa.Uuid(),
            sa.ForeignKey("datasets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("app_users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("measures", JSON_TYPE, nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index(
        "ix_forecast_batches_dataset_created", "forecast_batches", ["dataset_id", "created_at"]
    )
    op.add_column(
        "forecast_runs",
        sa.Column(
            "batch_id",
            sa.Uuid(),
            sa.ForeignKey(
                "forecast_batches.id",
                name="forecast_runs_batch_id_fkey",
                ondelete="SET NULL",
            ),
            nullable=True,
        ),
    )
    op.add_column("forecast_runs", sa.Column("unit", sa.String(40), nullable=True))
    op.create_index("ix_forecast_runs_batch", "forecast_runs", ["batch_id"])


def downgrade() -> None:
    op.drop_index("ix_forecast_runs_batch", table_name="forecast_runs")
    op.drop_column("forecast_runs", "unit")
    op.drop_column("forecast_runs", "batch_id")
    op.drop_index("ix_forecast_batches_dataset_created", table_name="forecast_batches")
    op.drop_table("forecast_batches")
