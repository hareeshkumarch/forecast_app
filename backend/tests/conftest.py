from __future__ import annotations

import asyncio
import itertools
import os
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

_STORAGE = Path(tempfile.mkdtemp(prefix="fp-tests-"))
os.environ["STORAGE_ROOT"] = str(_STORAGE)
os.environ["FORECAST_WORKERS"] = "1"
os.environ["FORECAST_WARMUP"] = "false"
os.environ["CREDENTIAL_SECRET_KEY"] = "test-key-not-a-real-secret"

_SQLITE_DB: Path | None = None
if os.environ.get("RUN_AGAINST_POSTGRES") != "1":
    _SQLITE_DB = _STORAGE / "test.db"
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_SQLITE_DB.as_posix()}"

from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import event  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.database.base import Base  # noqa: E402
from app.database.session import SessionFactory, engine  # noqa: E402
from app.main import app  # noqa: E402


def _removed(path: Path) -> bool:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        return False
    return True


class _SqliteFiles:
    def __init__(self, first: Path) -> None:
        self.current = first
        self.retired: list[Path] = []
        self._generation = itertools.count(1)

    def reset(self) -> None:
        self.retired = [path for path in self.retired if not _removed(path)]
        companions = (self.current.with_name(self.current.name + s) for s in ("", "-wal", "-shm"))
        held = [path for path in companions if not _removed(path)]
        if held:
            self.retired.extend(held)
            self.current = self.current.with_name(f"test-{next(self._generation)}.db")

    def route(self, _dialect, _record, cargs, _cparams) -> None:
        cargs[0] = self.current.as_posix()


_SQLITE_FILES = _SqliteFiles(_SQLITE_DB) if _SQLITE_DB is not None else None

if _SQLITE_FILES is not None:
    event.listen(engine.sync_engine, "do_connect", _SQLITE_FILES.route)

    @event.listens_for(engine.sync_engine, "connect")
    def _journal_in_memory(dbapi_connection, _record) -> None:
        # A cancelled connection may still finish on the replaced file and delete its journal by name.
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=MEMORY")
        cursor.close()


@pytest.fixture(autouse=True)
def _authentication_stays_off():
    from app.core.config import settings

    before = (settings.auth_enabled, settings.auth_require_approval)
    yield
    settings.auth_enabled, settings.auth_require_approval = before


@pytest.fixture(scope="session")
def storage_root() -> Path:
    return _STORAGE


@pytest.fixture(autouse=True)
def _rate_limits_start_fresh():
    from app.core.ratelimit import limiter

    limiter.forget_all()
    yield
    limiter.forget_all()


@pytest.fixture(autouse=True)
def _process_wide_state_starts_fresh():
    from app.core import auth, breaker, cache, lifecycle, metrics, streams
    from app.services import capacity_service
    from app.services.job_runner import scheduler

    cache.clear_all()
    breaker.reset_all()
    metrics.registry.reset()
    streams.registry.forget_all()
    scheduler.forget_all()
    capacity_service.forget()
    lifecycle.reset()
    auth.reset_caches()
    yield
    cache.clear_all()
    breaker.reset_all()
    streams.registry.forget_all()
    scheduler.forget_all()
    capacity_service.forget()
    lifecycle.reset()
    auth.reset_caches()


async def _reset_schema() -> None:
    await engine.dispose()

    if _SQLITE_FILES is None:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
            await connection.run_sync(Base.metadata.create_all)
        return

    _SQLITE_FILES.reset()

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)


async def _stop_background_work() -> None:
    current = asyncio.current_task()
    pending = [task for task in asyncio.all_tasks() if task is not current and not task.done()]
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


@pytest.fixture(autouse=True)
async def _schema() -> AsyncIterator[None]:
    await _reset_schema()
    yield
    await _stop_background_work()
    await engine.dispose()


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    async with SessionFactory() as db_session:
        yield db_session
        await db_session.rollback()


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test", timeout=180) as http:
        yield http
