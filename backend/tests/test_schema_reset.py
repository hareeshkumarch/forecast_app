from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import select

from app.models.entities import Dataset
from app.models.enums import DatasetStatus
from tests.conftest import _SQLITE_FILES, _reset_schema

pytestmark = pytest.mark.skipif(
    _SQLITE_FILES is None, reason="the orphaned writer this covers is a SQLite condition"
)


async def _a_write_lands(session) -> None:
    session.add(Dataset(name="after the reset", status=DatasetStatus.READY))
    await session.flush()
    assert (await session.execute(select(Dataset.name))).scalars().all() == ["after the reset"]


async def test_the_reset_survives_a_writer_that_never_lets_go(session):
    assert _SQLITE_FILES is not None
    squatter = sqlite3.connect(_SQLITE_FILES.current, isolation_level=None)
    try:
        squatter.execute("BEGIN EXCLUSIVE")

        await _reset_schema()

        await _a_write_lands(session)
    finally:
        squatter.close()


async def test_a_reset_keeps_the_file_a_worker_process_was_pointed_at(session):
    assert _SQLITE_FILES is not None
    shared = _SQLITE_FILES.current

    await _reset_schema()

    assert _SQLITE_FILES.current == shared
    await _a_write_lands(session)


async def test_the_reset_never_needs_to_delete_a_file_that_is_still_open(session, monkeypatch):
    assert _SQLITE_FILES is not None
    held = _SQLITE_FILES.current
    real_unlink = Path.unlink

    def locked_like_windows(path: Path, missing_ok: bool = False) -> None:
        if path == held:
            raise PermissionError(32, "The process cannot access the file", str(path))
        real_unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", locked_like_windows)
    await _reset_schema()

    assert _SQLITE_FILES.current != held
    assert held in _SQLITE_FILES.retired
    await _a_write_lands(session)

    monkeypatch.setattr(Path, "unlink", real_unlink)
    await _reset_schema()

    assert held not in _SQLITE_FILES.retired
    assert not held.exists()
