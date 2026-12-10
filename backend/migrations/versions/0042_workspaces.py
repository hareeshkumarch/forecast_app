from __future__ import annotations

import uuid

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0042"
down_revision: str | None = "0041"
branch_labels: str | None = None
depends_on: str | None = None

JSON_TYPE = sa.JSON().with_variant(JSONB(), "postgresql")

DEFAULT_WORKSPACE_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")

SCOPED = (
    "connectors",
    "connector_syncs",
    "datasets",
    "forecast_batches",
    "forecast_plans",
    "forecast_runs",
    "llm_usage_events",
    "export_jobs",
    "schema_mappings",
    "alerts",
    "data_audit",
)

REKEYED = (
    ("connectors", "uq_connectors_name", "uq_connectors_workspace_name", "name"),
    (
        "forecast_runs",
        "uq_forecast_runs_idempotency_key",
        "uq_forecast_runs_workspace_idempotency_key",
        "idempotency_key",
    ),
    (
        "schema_mappings",
        "uq_schema_mappings_fingerprint",
        "uq_schema_mappings_workspace_fingerprint",
        "fingerprint",
    ),
)


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    ]


def upgrade() -> None:
    workspaces = op.create_table(
        "workspaces",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        *_timestamps(),
        sa.UniqueConstraint("name", name="uq_workspaces_name"),
    )
    op.bulk_insert(workspaces, [{"id": DEFAULT_WORKSPACE_ID, "name": "Default"}])

    op.create_table(
        "workspace_members",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Uuid(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("app_users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("added_by", sa.String(320), nullable=True),
        *_timestamps(),
        sa.UniqueConstraint("workspace_id", "user_id", name="uq_workspace_members_member"),
    )
    op.create_index("ix_workspace_members_user", "workspace_members", ["user_id"])

    op.create_table(
        "service_accounts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Uuid(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("permissions", JSON_TYPE, nullable=False),
        sa.Column("token_prefix", sa.String(16), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("created_by", sa.String(320), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.UniqueConstraint("workspace_id", "name", name="uq_service_accounts_workspace_name"),
        sa.UniqueConstraint("token_hash", name="uq_service_accounts_token_hash"),
    )

    op.add_column(
        "app_users",
        sa.Column("confined", sa.Boolean(), nullable=False, server_default=sa.false()),
    )

    for table in SCOPED:
        op.add_column(table, sa.Column("workspace_id", sa.Uuid(), nullable=True))
        op.execute(
            sa.table(table, sa.column("workspace_id", sa.Uuid()))
            .update()
            .values(workspace_id=DEFAULT_WORKSPACE_ID)
        )
        op.alter_column(table, "workspace_id", nullable=False)
        op.create_foreign_key(f"{table}_workspace_id_fkey", table, "workspaces", ["workspace_id"], ["id"])
        op.create_index(f"ix_{table}_workspace_id", table, ["workspace_id"])

    for table, old, new, column in REKEYED:
        op.drop_constraint(old, table, type_="unique")
        op.create_unique_constraint(new, table, ["workspace_id", column])


def downgrade() -> None:
    for table, old, new, column in REKEYED:
        op.drop_constraint(new, table, type_="unique")
        op.create_unique_constraint(old, table, [column])

    for table in SCOPED:
        op.drop_index(f"ix_{table}_workspace_id", table_name=table)
        op.drop_constraint(f"{table}_workspace_id_fkey", table, type_="foreignkey")
        op.drop_column(table, "workspace_id")

    op.drop_column("app_users", "confined")
    op.drop_table("service_accounts")
    op.drop_index("ix_workspace_members_user", table_name="workspace_members")
    op.drop_table("workspace_members")
    op.drop_table("workspaces")
