from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.workspace import in_workspace
from app.database.base import utcnow
from app.models.entities import AppUser, Connector, ConnectorSync, Dataset, ForecastRun, Workspace
from app.models.enums import RunStatus
from app.schemas.activity import ActivityRead, PersonActivity, RunActivity, SyncActivity
from app.services.job_runner import as_utc

RECENT_RUNS = 15
PEOPLE_SHOWN = 30
ONLINE_WITHIN = timedelta(minutes=3)

_ACTIVE = (RunStatus.PENDING, RunStatus.RUNNING)


async def snapshot(session: AsyncSession) -> ActivityRead:
    now = utcnow()
    with in_workspace(None):
        return ActivityRead(
            at=now,
            running=await _runs(session, now, ForecastRun.status.in_(_ACTIVE), None),
            recent=await _runs(session, now, ForecastRun.status.not_in(_ACTIVE), RECENT_RUNS),
            syncs=await _syncs(session),
            people=await _people(session, now),
        )


async def _runs(
    session: AsyncSession, now: datetime, condition: ColumnElement[bool], limit: int | None
) -> list[RunActivity]:
    statement = (
        select(ForecastRun, Dataset.name, Workspace.name, AppUser.email)
        .join(Dataset, Dataset.id == ForecastRun.dataset_id)
        .join(Workspace, Workspace.id == ForecastRun.workspace_id)
        .outerjoin(AppUser, AppUser.id == ForecastRun.created_by_user_id)
        .where(condition)
        .order_by(ForecastRun.created_at.desc())
        .limit(limit)
    )
    stale_before = now - timedelta(seconds=settings.run_stale_after_seconds)
    return [
        RunActivity(
            id=run.id,
            name=run.name,
            status=run.status,
            stage=run.stage,
            progress=run.progress,
            workspace=workspace,
            dataset=dataset,
            started_by=email,
            trigger=run.plan_trigger,
            attempt=run.attempt,
            created_at=run.created_at,
            started_at=run.started_at,
            heartbeat_at=run.heartbeat_at,
            completed_at=run.completed_at,
            stalled=run.status is RunStatus.RUNNING
            and _before(run.heartbeat_at or run.started_at, stale_before),
            error_message=run.error_message,
        )
        for run, dataset, workspace, email in await session.execute(statement)
    ]


async def _syncs(session: AsyncSession) -> list[SyncActivity]:
    statement = (
        select(ConnectorSync, Connector.name, Dataset.name, Workspace.name, AppUser.email)
        .join(Connector, Connector.id == ConnectorSync.connector_id)
        .join(Dataset, Dataset.id == ConnectorSync.dataset_id)
        .join(Workspace, Workspace.id == ConnectorSync.workspace_id)
        .outerjoin(AppUser, AppUser.id == ConnectorSync.created_by_user_id)
        .where(ConnectorSync.running_since.is_not(None))
        .order_by(ConnectorSync.running_since)
    )
    return [
        SyncActivity(
            id=sync.id,
            connector=connector,
            dataset=dataset,
            workspace=workspace,
            started_by=email,
            running_since=sync.running_since,
            last_success_at=sync.last_success_at,
            consecutive_failures=sync.consecutive_failures,
        )
        for sync, connector, dataset, workspace, email in await session.execute(statement)
    ]


async def _people(session: AsyncSession, now: datetime) -> list[PersonActivity]:
    rows = await session.scalars(
        select(AppUser)
        .where(AppUser.last_seen_at.is_not(None))
        .order_by(AppUser.last_seen_at.desc())
        .limit(PEOPLE_SHOWN)
    )
    return [
        PersonActivity(
            id=row.id,
            email=row.email,
            name=row.name,
            role=row.role,
            status=row.status,
            last_seen_at=row.last_seen_at,
            online=not _before(row.last_seen_at, now - ONLINE_WITHIN),
        )
        for row in rows
    ]


def _before(moment: datetime | None, cutoff: datetime) -> bool:
    return moment is not None and as_utc(moment) < cutoff
