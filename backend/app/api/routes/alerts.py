from __future__ import annotations

import uuid

from fastapi import APIRouter, Query, Request

from app.api.deps import SessionDep
from app.schemas.automation import AlertRead
from app.services import alert_service, audit_service

router = APIRouter(prefix="/alerts", tags=["forecasts"])


@router.get("", response_model=list[AlertRead], summary="Open alerts, newest and most severe first")
async def list_alerts(
    session: SessionDep,
    include_resolved: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=alert_service.MAX_ALERTS),
) -> list[AlertRead]:
    alerts = await alert_service.list_alerts(
        session, include_resolved=include_resolved, limit=limit
    )
    return [AlertRead.model_validate(alert) for alert in alerts]


@router.post(
    "/{alert_id}/acknowledge",
    response_model=AlertRead,
    summary="Acknowledge an alert",
    description="The alert stays open until its cause clears, and comes back if it happens again.",
)
@audit_service.audited("alert", "acknowledge", key="alert_id")
async def acknowledge(alert_id: uuid.UUID, session: SessionDep, request: Request) -> AlertRead:
    alert = await alert_service.acknowledge(session, alert_id)
    audit_service.note(request, name=alert.title)
    return AlertRead.model_validate(alert)
