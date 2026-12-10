from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0040"
down_revision: str | None = "0039"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "driver_values",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "dataset_id",
            sa.Uuid(),
            sa.ForeignKey("datasets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("series_key", sa.String(600), nullable=False, server_default=""),
        sa.Column("target_date", sa.Date(), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("source", sa.String(300), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "dataset_id",
            "name",
            "series_key",
            "target_date",
            "published_at",
            name="uq_driver_values_version",
        ),
    )
    op.create_index(
        "ix_driver_values_lookup", "driver_values", ["dataset_id", "name", "series_key"]
    )


def downgrade() -> None:
    op.drop_index("ix_driver_values_lookup", table_name="driver_values")
    op.drop_table("driver_values")
