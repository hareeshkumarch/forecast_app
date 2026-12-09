from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0036"
down_revision: str | None = "0035"
branch_labels: str | None = None
depends_on: str | None = None

JSON_TYPE = sa.JSON().with_variant(JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "data_audit",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("workspace", sa.String(80), nullable=False),
        sa.Column("actor_email", sa.Text(), nullable=True),
        sa.Column("resource_type", sa.String(32), nullable=False),
        sa.Column("resource_id", sa.String(64), nullable=True),
        sa.Column("resource_name", sa.Text(), nullable=True),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("request_id", sa.String(64), nullable=True),
        sa.Column("detail", JSON_TYPE, nullable=True),
    )
    op.create_index("ix_data_audit_at", "data_audit", ["at"])
    op.create_index("ix_data_audit_resource", "data_audit", ["resource_type", "resource_id"])


def downgrade() -> None:
    op.drop_index("ix_data_audit_resource", table_name="data_audit")
    op.drop_index("ix_data_audit_at", table_name="data_audit")
    op.drop_table("data_audit")
