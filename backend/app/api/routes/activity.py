from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends, Query

from app.api.deps import SessionDep, require
from app.core.log_buffer import buffer
from app.core.permissions import Permission
from app.schemas.activity import ActivityRead, LogEntryRead, LogPage
from app.services import activity_service

router = APIRouter(
    prefix="/activity",
    tags=["activity"],
    dependencies=[Depends(require(Permission.AUDIT_READ))],
)


@router.get(
    "",
    response_model=ActivityRead,
    summary="What is running, and who is around",
    description=(
        "Forecast runs that are queued or running in any workspace, the latest finished runs, "
        "connector syncs in progress, and the people seen most recently. Administrators only."
    ),
)
async def activity(session: SessionDep) -> ActivityRead:
    return await activity_service.snapshot(session)


@router.get(
    "/logs",
    response_model=LogPage,
    summary="The latest log lines from this server",
    description=(
        "Newest first, from a fixed-size buffer this server process keeps in memory. Worker "
        "processes write to their own output and are not included. Administrators only."
    ),
)
async def logs(
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "DEBUG",
    search: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=200, ge=1, le=500),
) -> LogPage:
    entries = buffer.recent(level=logging.getLevelNamesMapping()[level], search=search, limit=limit)
    return LogPage(
        capacity=buffer.capacity,
        entries=[LogEntryRead.model_validate(entry) for entry in entries],
    )
