from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.database.target import connect_args, resolve_target
from app.models.append_only import install as install_append_only_guard
from app.models.workspace_scope import install as install_workspace_scope

active_target = resolve_target()

_backend = make_url(active_target.url).get_backend_name()

if _backend == "sqlite":
    _pool_options: dict[str, object] = {}
elif active_target.pooled:
    _pool_options = {"poolclass": NullPool}
else:
    _pool_options = {"pool_size": 10, "max_overflow": 5}

engine = create_async_engine(
    active_target.url,
    echo=False,
    pool_pre_ping=True,
    connect_args=connect_args(active_target),
    **_pool_options,
)


SessionFactory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

install_append_only_guard()
install_workspace_scope()


_TIMEOUTS_APPLY = _backend == "postgresql"


_BUDGET = "statement_timeout_seconds"


@event.listens_for(Session, "after_begin")
def _rearm_statement_timeout(session: Any, _transaction: Any, connection: Any) -> None:
    seconds = session.info.get(_BUDGET)
    if _TIMEOUTS_APPLY and seconds:
        connection.exec_driver_sql(f"SET LOCAL statement_timeout = {int(seconds * 1000)}")


async def _limit(session: AsyncSession, seconds: float) -> None:
    if not _TIMEOUTS_APPLY or seconds <= 0:
        return
    info = getattr(session, "info", None)
    if info is not None:
        info[_BUDGET] = seconds
        # `after_begin` arms the budget on the first statement of every transaction, so a
        # session that has not begun one needs nothing sent here. Sending it anyway opened a
        # transaction for every request, including those that never read the database, and
        # set the same timeout twice in a row.
        if not session.in_transaction():
            return
    await session.execute(text(f"SET LOCAL statement_timeout = {int(seconds * 1000)}"))


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionFactory() as session:
        try:
            await _limit(session, settings.db_statement_timeout_seconds)
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    async with SessionFactory() as session:
        try:
            await _limit(session, settings.db_write_timeout_seconds)
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
