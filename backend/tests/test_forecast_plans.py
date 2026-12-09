from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import polars as pl
import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import Permission, permission_for
from app.database.base import utcnow
from app.database.sample_data import generate_rows
from app.models.entities import Dataset, ForecastPlan, ForecastRun
from app.models.enums import AlertKind, AlertSeverity, PlanTrigger, RunStatus
from app.schemas.forecast import ForecastRunRequest
from app.services import alert_service, dataset_service, forecast_service, plan_service
from app.services.job_runner import as_utc
from tests.test_scoring import HORIZON, WITHHELD, _dataset, _months, _rows_through

SECRET = "sk-plan-secret-value"


@pytest.fixture
def dispatched(monkeypatch: pytest.MonkeyPatch) -> list[uuid.UUID]:
    sent: list[uuid.UUID] = []

    async def hold(_session: AsyncSession, run: ForecastRun) -> None:
        sent.append(run.id)

    monkeypatch.setattr(forecast_service, "dispatch_run", hold)
    return sent


def _request(dataset_id: uuid.UUID, **extra: object) -> ForecastRunRequest:
    return ForecastRunRequest.model_validate(
        {"dataset_id": str(dataset_id), "horizon": HORIZON, "max_folds": 1, **extra}
    )


async def _plan(
    session: AsyncSession,
    dataset_id: uuid.UUID,
    *,
    interval_minutes: int | None = None,
    on_new_data: bool = False,
    first: RunStatus = RunStatus.FAILED,
) -> uuid.UUID:
    plan, run = await plan_service.create_plan(
        session,
        _request(dataset_id),
        name="Monthly revenue",
        interval_minutes=interval_minutes,
        on_new_data=on_new_data,
        created_by_user_id=None,
    )
    run.status = first
    await session.commit()
    return plan.id


async def _runs(session: AsyncSession, plan_id: uuid.UUID) -> list[ForecastRun]:
    session.expire_all()
    return list(
        await session.scalars(
            select(ForecastRun)
            .where(ForecastRun.plan_id == plan_id)
            .order_by(ForecastRun.created_at)
        )
    )


async def _due_now(session: AsyncSession, plan_id: uuid.UUID) -> None:
    await session.execute(
        update(ForecastPlan)
        .where(ForecastPlan.id == plan_id)
        .values(next_run_at=utcnow() - timedelta(minutes=1))
    )
    await session.commit()


def test_a_plan_keeps_its_settings_and_seals_the_llm_key() -> None:
    request = _request(uuid.uuid4(), target_column="revenue", llm_api_key=SECRET)

    stored = plan_service.stored_settings(request)
    plan = ForecastPlan(settings=stored)

    assert SECRET not in json.dumps(stored)
    assert "llm_api_key" not in stored and "_secrets" in stored
    assert "_secrets" not in plan_service.visible_settings(plan)
    assert plan_service.request_of(plan) == request


async def test_saving_a_plan_starts_its_first_run(
    client: AsyncClient, session: AsyncSession, dispatched: list[uuid.UUID]
) -> None:
    dataset_id = await _dataset(session, generate_rows(), "Panel")

    response = await client.post(
        "/api/forecast-plans",
        json={
            "name": "Monthly revenue",
            "run": {"dataset_id": str(dataset_id), "horizon": HORIZON, "max_folds": 1},
            "interval_minutes": 1440,
            "on_new_data": True,
        },
    )

    assert response.status_code == 202, response.text
    plan = response.json()
    assert plan["settings"]["horizon"] == HORIZON
    assert plan["interval_minutes"] == 1440 and plan["on_new_data"] is True
    (run,) = plan["runs"]
    assert run["plan_id"] == plan["id"] and run["plan_trigger"] == "manual"
    assert dispatched == [uuid.UUID(run["id"])]
    next_run = as_utc(datetime.fromisoformat(plan["next_run_at"]))
    assert timedelta(hours=23) < next_run - utcnow() <= timedelta(hours=24)

    listed = (
        await client.get("/api/forecast-plans", params={"dataset_id": str(dataset_id)})
    ).json()
    assert [row["id"] for row in listed] == [plan["id"]]


async def test_a_plan_its_first_run_refuses_is_not_saved(
    client: AsyncClient, session: AsyncSession, dispatched: list[uuid.UUID]
) -> None:
    dataset_id = await _dataset(session, generate_rows(), "Panel")

    response = await client.post(
        "/api/forecast-plans",
        json={
            "name": "Broken",
            "run": {"dataset_id": str(dataset_id), "target_column": "region"},
        },
    )

    assert response.status_code == 422, response.text
    assert (await client.get("/api/forecast-plans")).json() == []
    assert dispatched == []


async def test_a_due_plan_runs_once_on_schedule(
    session: AsyncSession, dispatched: list[uuid.UUID]
) -> None:
    dataset_id = await _dataset(session, generate_rows(), "Panel")
    plan_id = await _plan(session, dataset_id, interval_minutes=60)

    assert await plan_service.run_due() == 0, "the plan is not due yet"

    await _due_now(session, plan_id)
    assert await plan_service.run_due() == 1
    assert await plan_service.run_due() == 0, "the schedule moved on"

    first, scheduled = await _runs(session, plan_id)
    assert scheduled.plan_trigger is PlanTrigger.SCHEDULE
    assert dispatched == [scheduled.id]
    plan = await session.get(ForecastPlan, plan_id)
    assert plan is not None and plan.next_run_at is not None
    assert as_utc(plan.next_run_at) - utcnow() > timedelta(minutes=55)


async def test_a_plan_waits_for_its_previous_run_to_finish(
    session: AsyncSession, dispatched: list[uuid.UUID]
) -> None:
    dataset_id = await _dataset(session, generate_rows(), "Panel")
    plan_id = await _plan(session, dataset_id, interval_minutes=60, first=RunStatus.RUNNING)
    await _due_now(session, plan_id)

    assert await plan_service.run_due() == 0
    assert len(await _runs(session, plan_id)) == 1
    plan = await session.get(ForecastPlan, plan_id)
    assert plan is not None and plan.next_run_at is not None
    assert as_utc(plan.next_run_at) < utcnow(), "still due, so it runs once the last run ends"


async def test_new_data_starts_a_plan_that_watches_its_dataset(
    session: AsyncSession, dispatched: list[uuid.UUID]
) -> None:
    cutoff = _months()[-(WITHHELD + 1)]
    dataset_id = await _dataset(session, _rows_through(cutoff), "Through the cutoff")
    plan_id = await _plan(session, dataset_id, on_new_data=True)

    assert await plan_service.run_due() == 0, "nothing changed since the first run"

    await _publish_everything(session, dataset_id)
    assert await plan_service.run_due() == 1
    assert await plan_service.run_due() == 0, "the same data starts one run"

    _first, triggered = await _runs(session, plan_id)
    assert triggered.plan_trigger is PlanTrigger.NEW_DATA
    assert triggered.dataset_version_id is not None


async def test_a_plan_that_cannot_start_says_why_and_raises_one_alert(
    session: AsyncSession, dispatched: list[uuid.UUID]
) -> None:
    dataset_id = await _dataset(session, generate_rows(), "Panel")
    plan_id = await _plan(session, dataset_id, interval_minutes=60, first=RunStatus.COMPLETED)
    plan = await session.get(ForecastPlan, plan_id)
    assert plan is not None
    plan.settings = {**plan.settings, "target_column": "gone"}
    await session.commit()
    await _due_now(session, plan_id)

    assert await plan_service.run_due() == 0
    session.expire_all()
    plan = await session.get(ForecastPlan, plan_id)
    assert plan is not None and "'gone' is not a column" in (plan.last_error or "")
    assert plan.next_run_at is not None and as_utc(plan.next_run_at) > utcnow()

    for _ in range(2):
        await alert_service.evaluate(session)
        await session.commit()
    (alert,) = [
        alert
        for alert in await alert_service.list_alerts(session)
        if alert.kind is AlertKind.RUN_FAILED
    ]
    assert alert.subject_id == plan_id and alert.severity is AlertSeverity.CRITICAL
    assert alert.occurrences == 1 and "'gone' is not a column" in alert.message

    plan.settings = {**plan.settings, "target_column": "revenue"}
    await session.commit()
    await _due_now(session, plan_id)
    assert await plan_service.run_due() == 1
    session.expire_all()
    outcome = await alert_service.evaluate(session)
    assert [resolved.id for resolved in outcome.resolved] == [alert.id]


async def test_a_plan_can_be_run_paused_changed_and_deleted(
    client: AsyncClient, session: AsyncSession, dispatched: list[uuid.UUID]
) -> None:
    dataset_id = await _dataset(session, generate_rows(), "Panel")
    plan_id = await _plan(session, dataset_id, first=RunStatus.PENDING)

    busy = await client.post(f"/api/forecast-plans/{plan_id}/run")
    assert busy.status_code == 409, busy.text

    await session.execute(update(ForecastRun).values(status=RunStatus.COMPLETED))
    await session.commit()
    started = await client.post(f"/api/forecast-plans/{plan_id}/run")
    assert started.status_code == 202, started.text
    assert started.json()["plan_trigger"] == "manual"

    changed = await client.patch(
        f"/api/forecast-plans/{plan_id}", json={"interval_minutes": 120, "enabled": False}
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["interval_minutes"] == 120 and changed.json()["enabled"] is False
    assert changed.json()["next_run_at"] is not None

    unscheduled = await client.patch(
        f"/api/forecast-plans/{plan_id}", json={"interval_minutes": None}
    )
    assert unscheduled.json()["next_run_at"] is None

    deleted = await client.delete(f"/api/forecast-plans/{plan_id}")
    assert deleted.status_code == 204
    assert (await client.get(f"/api/forecast-plans/{plan_id}")).status_code == 404
    session.expire_all()
    runs = list(await session.scalars(select(ForecastRun)))
    assert len(runs) == 2 and all(run.plan_id is None for run in runs)


def test_plans_and_alerts_need_the_forecast_permission() -> None:
    assert permission_for("POST", "/api/forecast-plans") is Permission.FORECAST_RUN
    assert permission_for("DELETE", "/api/forecast-plans/x") is Permission.FORECAST_RUN
    assert permission_for("POST", "/api/alerts/x/acknowledge") is Permission.FORECAST_RUN
    assert permission_for("GET", "/api/alerts") is Permission.READ


async def _publish_everything(session: AsyncSession, dataset_id: uuid.UUID) -> None:
    full = await session.get(Dataset, await _dataset(session, generate_rows(), "Everything"))
    dataset = await dataset_service.get_dataset(session, dataset_id)
    assert full is not None
    frame = pl.read_parquet(Path(full.parquet_path or ""))
    await dataset_service.publish_frame(session, dataset, frame)
    await session.commit()
