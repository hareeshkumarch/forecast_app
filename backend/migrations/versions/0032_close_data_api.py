from __future__ import annotations

from alembic import context, op

from app.database.exposure import lock_down

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    if not context.is_offline_mode():
        lock_down(op.get_bind())


def downgrade() -> None:
    pass
