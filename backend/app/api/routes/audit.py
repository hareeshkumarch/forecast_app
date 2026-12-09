from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query

from app.api.deps import SessionDep, require
from app.core.config import settings
from app.core.permissions import Permission
from app.schemas.audit import DataAuditPage, DataAuditRead
from app.services import audit_service

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get(
    "/changes",
    response_model=DataAuditPage,
    dependencies=[Depends(require(Permission.AUDIT_READ))],
    summary="Who changed which data, and how it turned out",
    description=(
        "Append-only record of every change to datasets, mappings, connectors, forecast "
        "runs, batches, scores, scenarios and insight wording in this workspace, including "
        "attempts that were refused or failed, and the outcome of each forecast run. Request "
        "bodies are never stored, so connector credentials and API keys cannot reach it."
    ),
)
async def data_changes(
    session: SessionDep,
    resource_type: str | None = Query(default=None, max_length=32),
    resource_id: str | None = Query(default=None, max_length=64),
    action: str | None = Query(default=None, max_length=32),
    outcome: audit_service.Outcome | None = None,
    actor: str | None = Query(default=None, max_length=200, description="Part of an email."),
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> DataAuditPage:
    total, rows = await audit_service.history(
        session,
        resource_type=resource_type,
        resource_id=resource_id,
        action=action,
        outcome=outcome,
        actor=actor,
        since=since,
        until=until,
        limit=limit,
        offset=offset,
    )
    return DataAuditPage(
        workspace=settings.workspace_name,
        total=total,
        limit=limit,
        offset=offset,
        resource_types=audit_service.resource_types(),
        rows=[DataAuditRead.model_validate(row) for row in rows],
    )
