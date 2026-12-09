from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0039"
down_revision: str | None = "0038"
branch_labels: str | None = None
depends_on: str | None = None

JSON_TYPE = sa.JSON().with_variant(JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "forecast_plans",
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
        sa.Column("settings", JSON_TYPE, nullable=False),
        sa.Column("interval_minutes", sa.Integer(), nullable=True),
        sa.Column("on_new_data", sa.Boolean(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_content_sha256", sa.String(64), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("last_error_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_forecast_plans_dataset", "forecast_plans", ["dataset_id"])
    op.create_index("ix_forecast_plans_due", "forecast_plans", ["next_run_at"])
    op.create_index("ix_forecast_plans_created_by", "forecast_plans", ["created_by_user_id"])

    op.add_column(
        "forecast_runs",
        sa.Column(
            "plan_id",
            sa.Uuid(),
            sa.ForeignKey(
                "forecast_plans.id", name="forecast_runs_plan_id_fkey", ondelete="SET NULL"
            ),
            nullable=True,
        ),
    )
    op.add_column("forecast_runs", sa.Column("plan_trigger", sa.String(32), nullable=True))
    op.create_index("ix_forecast_runs_plan_created", "forecast_runs", ["plan_id", "created_at"])

    op.create_table(
        "alerts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("severity", sa.String(32), nullable=False),
        sa.Column("subject_type", sa.String(32), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("fingerprint", sa.String(120), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column(
            "run_id",
            sa.Uuid(),
            sa.ForeignKey("forecast_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("last_event", sa.String(120), nullable=True),
        sa.Column("occurrences", sa.Integer(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "uq_alerts_open_fingerprint",
        "alerts",
        ["fingerprint"],
        unique=True,
        postgresql_where=sa.text("resolved_at IS NULL"),
        sqlite_where=sa.text("resolved_at IS NULL"),
    )
    op.create_index("ix_alerts_resolved_seen", "alerts", ["resolved_at", "last_seen_at"])
    op.create_index("ix_alerts_run", "alerts", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_alerts_run", table_name="alerts")
    op.drop_index("ix_alerts_resolved_seen", table_name="alerts")
    op.drop_index("uq_alerts_open_fingerprint", table_name="alerts")
    op.drop_table("alerts")
    op.drop_index("ix_forecast_runs_plan_created", table_name="forecast_runs")
    op.drop_column("forecast_runs", "plan_trigger")
    op.drop_column("forecast_runs", "plan_id")
    op.drop_index("ix_forecast_plans_created_by", table_name="forecast_plans")
    op.drop_index("ix_forecast_plans_due", table_name="forecast_plans")
    op.drop_index("ix_forecast_plans_dataset", table_name="forecast_plans")
    op.drop_table("forecast_plans")
