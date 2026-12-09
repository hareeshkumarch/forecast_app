from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("forecast_series", sa.Column("model_forecast_total", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("forecast_series", "model_forecast_total")
