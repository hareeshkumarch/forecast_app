from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0038"
down_revision: str | None = "0037"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("dataset_versions", sa.Column("parquet_path", sa.String(600), nullable=True))
    op.execute(
        "UPDATE dataset_versions SET parquet_path = COALESCE(("
        "SELECT datasets.parquet_path FROM datasets "
        "WHERE datasets.id = dataset_versions.dataset_id), '')"
    )
    op.alter_column(
        "dataset_versions", "parquet_path", existing_type=sa.String(600), nullable=False
    )

    op.create_table(
        "connector_syncs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "connector_id",
            sa.Uuid(),
            sa.ForeignKey("connectors.id", ondelete="CASCADE"),
            nullable=False,
        ),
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
        sa.Column("schema_name", sa.String(200), nullable=True),
        sa.Column("table_name", sa.String(200), nullable=True),
        sa.Column("query", sa.Text(), nullable=True),
        sa.Column("row_limit", sa.Integer(), nullable=False),
        sa.Column("cursor_column", sa.String(200), nullable=True),
        sa.Column("cursor_value", sa.String(200), nullable=True),
        sa.Column("interval_minutes", sa.Integer(), nullable=True),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("running_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consecutive_failures", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("review_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("dataset_id", name="uq_connector_syncs_dataset"),
    )
    op.create_index("ix_connector_syncs_connector", "connector_syncs", ["connector_id"])
    op.create_index("ix_connector_syncs_due", "connector_syncs", ["next_run_at"])
    op.create_index("ix_connector_syncs_created_by", "connector_syncs", ["created_by_user_id"])

    op.create_table(
        "connector_sync_attempts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "sync_id",
            sa.Uuid(),
            sa.ForeignKey("connector_syncs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("mode", sa.String(32), nullable=False),
        sa.Column("outcome", sa.String(32), nullable=False),
        sa.Column("rows_fetched", sa.Integer(), nullable=False),
        sa.Column("rows_total", sa.Integer(), nullable=True),
        sa.Column("cursor_from", sa.String(200), nullable=True),
        sa.Column("cursor_to", sa.String(200), nullable=True),
        sa.Column(
            "version_id",
            sa.Uuid(),
            sa.ForeignKey("dataset_versions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("message", sa.Text(), nullable=True),
    )
    op.create_index(
        "ix_connector_sync_attempts_sync_started",
        "connector_sync_attempts",
        ["sync_id", "started_at"],
    )
    op.create_index("ix_connector_sync_attempts_version", "connector_sync_attempts", ["version_id"])


def downgrade() -> None:
    op.drop_index("ix_connector_sync_attempts_version", table_name="connector_sync_attempts")
    op.drop_index("ix_connector_sync_attempts_sync_started", table_name="connector_sync_attempts")
    op.drop_table("connector_sync_attempts")
    op.drop_index("ix_connector_syncs_created_by", table_name="connector_syncs")
    op.drop_index("ix_connector_syncs_due", table_name="connector_syncs")
    op.drop_index("ix_connector_syncs_connector", table_name="connector_syncs")
    op.drop_table("connector_syncs")
    op.drop_column("dataset_versions", "parquet_path")
