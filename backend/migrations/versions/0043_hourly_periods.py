from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0043"
down_revision: str | None = "0042"
branch_labels: str | None = None
depends_on: str | None = None

COLUMNS = (
    ("forecast_points", "period", False),
    ("forecast_runs", "history_start", True),
    ("forecast_runs", "history_end", True),
    ("forecast_runs", "forecast_start", True),
    ("forecast_runs", "forecast_end", True),
)


def _retype(source: sa.types.TypeEngine, target: sa.types.TypeEngine, cast: str) -> None:
    postgres = op.get_bind().dialect.name == "postgresql"
    for table, column, nullable in COLUMNS:
        using = {"postgresql_using": f"{column}::{cast}"} if postgres else {}
        with op.batch_alter_table(table) as batch:
            batch.alter_column(
                column,
                existing_type=source,
                type_=target,
                existing_nullable=nullable,
                **using,
            )


def upgrade() -> None:
    _retype(sa.Date(), sa.DateTime(timezone=False), "timestamp")


def downgrade() -> None:
    _retype(sa.DateTime(timezone=False), sa.Date(), "date")
