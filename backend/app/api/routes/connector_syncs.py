from __future__ import annotations

import uuid

from fastapi import APIRouter, Query, Request, Response, status

from app.api.deps import SessionDep
from app.models.enums import SyncMode
from app.schemas.connector import (
    ConnectorSyncRead,
    ConnectorSyncRun,
    ConnectorSyncUpdate,
    SyncAttemptRead,
)
from app.services import audit_service, sync_service

router = APIRouter(prefix="/connector-syncs", tags=["connectors"])


@router.get("", response_model=list[ConnectorSyncRead], summary="List connector syncs")
async def list_syncs(
    session: SessionDep, connector_id: uuid.UUID | None = Query(default=None)
) -> list[ConnectorSyncRead]:
    rows = await sync_service.list_syncs(session, connector_id=connector_id)
    return [ConnectorSyncRead.of(row) for row in rows]


@router.get("/{sync_id}", response_model=ConnectorSyncRead, summary="Get a connector sync")
async def get_sync(sync_id: uuid.UUID, session: SessionDep) -> ConnectorSyncRead:
    return ConnectorSyncRead.of(await sync_service.get_row(session, sync_id))


@router.get(
    "/{sync_id}/attempts",
    response_model=list[SyncAttemptRead],
    summary="Recent attempts of a connector sync",
)
async def list_attempts(sync_id: uuid.UUID, session: SessionDep) -> list[SyncAttemptRead]:
    attempts = await sync_service.attempts_of(session, sync_id)
    return [SyncAttemptRead.model_validate(attempt) for attempt in attempts]


@router.patch("/{sync_id}", response_model=ConnectorSyncRead, summary="Change a connector sync")
@audit_service.audited("connector_sync", "update", key="sync_id")
async def update_sync(
    sync_id: uuid.UUID, payload: ConnectorSyncUpdate, session: SessionDep, request: Request
) -> ConnectorSyncRead:
    changes = payload.model_dump(exclude_unset=True)
    await sync_service.update_sync(session, sync_id, changes)
    row = await sync_service.get_row(session, sync_id)
    audit_service.note(request, name=row.dataset_name, **changes)
    return ConnectorSyncRead.of(row)


@router.post(
    "/{sync_id}/run",
    response_model=SyncAttemptRead,
    summary="Sync now, backfill, or publish a changed schema",
)
@audit_service.audited("connector_sync", "run", key="sync_id")
async def run_sync(
    sync_id: uuid.UUID, payload: ConnectorSyncRun, request: Request
) -> SyncAttemptRead:
    backfill = payload.since is not None or payload.full
    audit_service.note(
        request, since=payload.since, full=payload.full, accept_schema=payload.accept_schema
    )
    attempt = await sync_service.run_now(
        sync_id,
        mode=SyncMode.BACKFILL if backfill else SyncMode.MANUAL,
        since=payload.since,
        full=payload.full,
        accept_schema=payload.accept_schema,
    )
    audit_service.note(request, outcome=attempt.outcome.value, rows=attempt.rows_fetched)
    return SyncAttemptRead.model_validate(attempt)


@router.delete(
    "/{sync_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Stop syncing (the dataset stays)",
)
@audit_service.audited("connector_sync", "delete", key="sync_id")
async def stop_sync(sync_id: uuid.UUID, session: SessionDep, request: Request) -> Response:
    row = await sync_service.get_row(session, sync_id)
    audit_service.note(request, name=row.dataset_name)
    await sync_service.stop_sync(session, sync_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
