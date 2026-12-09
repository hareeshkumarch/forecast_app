from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

import app.models  # noqa: F401
from app.database.base import Base
from app.database.exposure import lock_down
from app.database.target import resolve_target

target = resolve_target()

config = context.config
config.set_main_option("sqlalchemy.url", target.sync_url.replace("%", "%%"))

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=target.sync_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    upgraded: list[str] = []

    def note_upgrade(*, step, **_: object) -> None:
        if step.is_upgrade:
            upgraded.append(step.up_revision_id)

    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            on_version_apply=note_upgrade,
        )
        with context.begin_transaction():
            context.run_migrations()
            if upgraded:
                lock_down(connection)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
