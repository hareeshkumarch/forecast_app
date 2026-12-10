from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.logging import get_logger
from app.core.security import decrypt_credentials, encrypt_credentials
from app.database.base import utcnow
from app.database.session import session_scope
from app.models.entities import Dataset, ForecastPlan, ForecastRun
from app.models.enums import PlanTrigger, RunStatus
from app.schemas.forecast import ForecastRunRequest
from app.services import forecast_service, lineage_service
from app.services.job_runner import as_utc

logger = get_logger(__name__)

RECENT_RUNS = 5
SECRET_FIELDS = frozenset({"llm_api_key"})
ACTIVE = (RunStatus.PENDING, RunStatus.RUNNING)


@dataclass(slots=True)
class PlanState:
    plan: ForecastPlan
    runs: list[ForecastRun] = field(default_factory=list)


RETIRED_SETTINGS = frozenset({"prophet_interval_width"})


def stored_settings(request: ForecastRunRequest) -> dict[str, Any]:
    stored = request.model_dump(mode="json", exclude=set(SECRET_FIELDS))
    secrets = {name: getattr(request, name) for name in SECRET_FIELDS if getattr(request, name)}
    if secrets:
        stored["_secrets"], _ = encrypt_credentials(secrets)
    return stored


def request_of(plan: ForecastPlan) -> ForecastRunRequest:
    stored = {
        key: value for key, value in (plan.settings or {}).items() if key not in RETIRED_SETTINGS
    }
    ciphertext = stored.pop("_secrets", None)
    if isinstance(ciphertext, str):
        stored.update(decrypt_credentials(ciphertext))
    return ForecastRunRequest.model_validate(stored)


def visible_settings(plan: ForecastPlan) -> dict[str, Any]:
    return {key: value for key, value in (plan.settings or {}).items() if key != "_secrets"}


async def create_plan(
    session: AsyncSession,
    request: ForecastRunRequest,
    *,
    name: str,
    interval_minutes: int | None,
    on_new_data: bool,
    created_by_user_id: uuid.UUID | None,
) -> tuple[ForecastPlan, ForecastRun]:
    plan = ForecastPlan(
        dataset_id=request.dataset_id,
        created_by_user_id=created_by_user_id,
        name=name,
        settings=stored_settings(request),
        interval_minutes=interval_minutes,
        on_new_data=on_new_data,
        enabled=True,
        next_run_at=_next_run(utcnow(), interval_minutes),
    )
    session.add(plan)
    await session.flush()
    run, _ = await _start(session, plan, PlanTrigger.MANUAL, idempotency_key=None)
    return plan, run


async def get_plan(session: AsyncSession, plan_id: uuid.UUID) -> ForecastPlan:
    plan = await session.get(ForecastPlan, plan_id, populate_existing=True)
    if plan is None:
        raise NotFoundError(f"No forecast plan with id {plan_id}.")
    return plan


async def get_state(session: AsyncSession, plan_id: uuid.UUID) -> PlanState:
    return (await _states(session, [await get_plan(session, plan_id)]))[0]


async def list_plans(
    session: AsyncSession, *, dataset_id: uuid.UUID | None = None
) -> list[PlanState]:
    query = select(ForecastPlan).order_by(ForecastPlan.created_at.desc(), ForecastPlan.id.desc())
    if dataset_id is not None:
        query = query.where(ForecastPlan.dataset_id == dataset_id)
    return await _states(session, list(await session.scalars(query)))


async def update_plan(
    session: AsyncSession, plan_id: uuid.UUID, changes: Mapping[str, Any]
) -> ForecastPlan:
    plan = await get_plan(session, plan_id)
    if "name" in changes:
        plan.name = changes["name"]
    if "on_new_data" in changes:
        plan.on_new_data = changes["on_new_data"]
        if plan.on_new_data:
            dataset = await session.get(Dataset, plan.dataset_id)
            plan.last_content_sha256 = (
                None if dataset is None else await lineage_service.stamp_content(dataset)
            )
    if "enabled" in changes:
        plan.enabled = changes["enabled"]
    if "interval_minutes" in changes or ("enabled" in changes and plan.enabled):
        if "interval_minutes" in changes:
            plan.interval_minutes = changes["interval_minutes"]
        plan.next_run_at = _next_run(utcnow(), plan.interval_minutes)
    await session.flush()
    return plan


async def delete_plan(session: AsyncSession, plan_id: uuid.UUID) -> ForecastPlan:
    plan = await get_plan(session, plan_id)
    await session.execute(
        update(ForecastRun).where(ForecastRun.plan_id == plan.id).values(plan_id=None)
    )
    await session.delete(plan)
    await session.flush()
    return plan


async def run_plan(session: AsyncSession, plan_id: uuid.UUID) -> ForecastRun:
    plan = await get_plan(session, plan_id)
    if await _active_run(session, plan.id) is not None:
        raise ConflictError("This plan already has a forecast in progress.")
    run, _ = await _start(session, plan, PlanTrigger.MANUAL, idempotency_key=None)
    return run


async def run_due() -> int:
    now = utcnow()
    async with session_scope() as session:
        scheduled = list(
            await session.scalars(
                select(ForecastPlan.id)
                .where(ForecastPlan.enabled.is_(True))
                .where(ForecastPlan.interval_minutes.is_not(None))
                .where(ForecastPlan.next_run_at <= now)
                .order_by(ForecastPlan.next_run_at)
                .limit(settings.automation_batch)
            )
        )
        watching = list(
            await session.scalars(
                select(ForecastPlan.id)
                .where(ForecastPlan.enabled.is_(True))
                .where(ForecastPlan.on_new_data.is_(True))
                .order_by(ForecastPlan.updated_at)
            )
        )

    started = 0
    for plan_id in scheduled:
        started += await _fire(plan_id, PlanTrigger.SCHEDULE)
    for plan_id in watching:
        started += await _fire(plan_id, PlanTrigger.NEW_DATA)
    return started


async def _fire(plan_id: uuid.UUID, trigger: PlanTrigger) -> bool:
    now = utcnow()
    async with session_scope() as session:
        plan = await session.get(ForecastPlan, plan_id)
        dataset = None if plan is None else await session.get(Dataset, plan.dataset_id)
        if plan is None or dataset is None or not plan.enabled:
            return False
        if await _active_run(session, plan.id) is not None:
            return False

        stamp = await lineage_service.stamp_content(dataset)
        if trigger is PlanTrigger.NEW_DATA:
            if stamp is None or stamp == plan.last_content_sha256:
                return False
            key = f"plan:{plan.id}:data:{stamp[:16]}"
        else:
            due = as_utc(plan.next_run_at) if plan.next_run_at is not None else now
            if due > now:
                return False
            key = f"plan:{plan.id}:at:{int(due.timestamp())}"
            plan.next_run_at = _next_run(now, plan.interval_minutes)

        try:
            async with session.begin_nested():
                run, created = await _start(session, plan, trigger, idempotency_key=key)
        except Exception as error:
            if not isinstance(error, AppError):
                logger.warning("Forecast plan %s could not start a run", plan.id, exc_info=True)
            plan.last_error = (
                error.message if isinstance(error, AppError) else "The forecast could not start."
            )
            plan.last_error_at = now
            plan.last_content_sha256 = stamp
            await session.commit()
            return False

        await session.commit()
        if created:
            await forecast_service.dispatch_run(session, run)
        return created


async def _start(
    session: AsyncSession,
    plan: ForecastPlan,
    trigger: PlanTrigger,
    *,
    idempotency_key: str | None,
) -> tuple[ForecastRun, bool]:
    request = request_of(plan)
    run, created = await forecast_service.create_or_join_run(
        session,
        idempotency_key=idempotency_key,
        created_by_user_id=plan.created_by_user_id,
        dataset_id=plan.dataset_id,
        name=request.name or plan.name,
        target_column=request.target_column,
        aggregation=request.aggregation,
        unit=request.unit,
        plan_id=plan.id,
        plan_trigger=trigger,
        **request.shared_settings(),
    )
    dataset = await session.get(Dataset, plan.dataset_id)
    plan.last_content_sha256 = None if dataset is None else dataset.content_sha256
    plan.last_error = None
    plan.last_error_at = None
    await session.flush()
    return run, created


async def _active_run(session: AsyncSession, plan_id: uuid.UUID) -> ForecastRun | None:
    return await session.scalar(
        select(ForecastRun)
        .where(ForecastRun.plan_id == plan_id, ForecastRun.status.in_(ACTIVE))
        .limit(1)
    )


async def _states(session: AsyncSession, plans: list[ForecastPlan]) -> list[PlanState]:
    if not plans:
        return []
    runs = await session.scalars(
        select(ForecastRun)
        .where(ForecastRun.plan_id.in_([plan.id for plan in plans]))
        .order_by(ForecastRun.created_at.desc(), ForecastRun.id.desc())
    )
    recent: dict[uuid.UUID, list[ForecastRun]] = defaultdict(list)
    for run in runs:
        if run.plan_id is not None and len(recent[run.plan_id]) < RECENT_RUNS:
            recent[run.plan_id].append(run)
    return [PlanState(plan=plan, runs=recent.get(plan.id, [])) for plan in plans]


def _next_run(now: datetime, interval_minutes: int | None) -> datetime | None:
    return None if interval_minutes is None else now + timedelta(minutes=interval_minutes)
