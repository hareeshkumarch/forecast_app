from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.database.base import utcnow
from app.database.sample_data import generate_rows
from app.models.entities import Alert, ConnectorSync, ForecastRun, MailOutbox
from app.models.enums import AlertKind, AlertSeverity, RunStatus, SyncState
from app.services import alert_service, automation_service, forecast_service, scoring_service
from tests.test_connector_sync import _connected, _rows, _source
from tests.test_forecast_plans import _plan, _publish_everything, dispatched  # noqa: F401
from tests.test_scoring import (
    HORIZON,
    WITHHELD,
    _dataset,
    _months,
    _rows_through,
    _run_on,
    _scaled,
)

DRIFT_FACTOR = 3.0


async def _evaluate(session: AsyncSession) -> alert_service.AlertPass:
    session.expire_all()
    outcome = await alert_service.evaluate(session)
    await session.commit()
    return outcome


async def _open(session: AsyncSession, kind: AlertKind) -> list[Alert]:
    session.expire_all()
    return [alert for alert in await alert_service.list_alerts(session) if alert.kind is kind]


async def _failed_run(session: AsyncSession, dataset_id: uuid.UUID) -> uuid.UUID:
    run = await forecast_service.create_run(
        session, dataset_id=dataset_id, name="Quarter close", horizon=HORIZON
    )
    run.status = RunStatus.FAILED
    run.error_message = "The worker ran out of memory."
    await session.commit()
    return run.id


async def test_a_failed_run_raises_one_alert_until_it_is_retried(session: AsyncSession) -> None:
    dataset_id = await _dataset(session, generate_rows(), "Panel")
    run_id = await _failed_run(session, dataset_id)

    opened = (await _evaluate(session)).opened
    assert [alert.subject_id for alert in opened] == [run_id]
    assert (await _evaluate(session)).opened == [], "the same failure is not raised twice"
    (alert,) = await _open(session, AlertKind.RUN_FAILED)
    assert alert.severity is AlertSeverity.CRITICAL and alert.run_id == run_id
    assert alert.message == "The worker ran out of memory." and alert.occurrences == 1

    await forecast_service.retry_run(session, run_id)
    await session.commit()
    assert [resolved.id for resolved in (await _evaluate(session)).resolved] == [alert.id]
    assert await _open(session, AlertKind.RUN_FAILED) == []


async def test_a_plan_that_keeps_failing_is_one_alert_that_counts(
    client: AsyncClient,
    session: AsyncSession,
    dispatched: list[uuid.UUID],  # noqa: F811
) -> None:
    dataset_id = await _dataset(session, generate_rows(), "Panel")
    plan_id = await _plan(session, dataset_id)
    await _evaluate(session)
    (alert,) = await _open(session, AlertKind.RUN_FAILED)
    assert alert.subject_type == "plan" and alert.subject_id == plan_id

    acknowledged = await client.post(f"/api/alerts/{alert.id}/acknowledge")
    assert acknowledged.status_code == 200, acknowledged.text
    assert acknowledged.json()["acknowledged_at"] is not None

    again = await client.post(f"/api/forecast-plans/{plan_id}/run")
    assert again.status_code == 202, again.text
    await session.execute(
        update(ForecastRun)
        .where(ForecastRun.id == uuid.UUID(again.json()["id"]))
        .values(status=RunStatus.FAILED, error_message="Still broken.")
    )
    await session.commit()

    outcome = await _evaluate(session)
    assert outcome.opened == [] and [row.id for row in outcome.repeated] == [alert.id]
    (alert,) = await _open(session, AlertKind.RUN_FAILED)
    assert alert.occurrences == 2 and alert.acknowledged_at is None
    assert alert.message == "Still broken."

    alert_id = str(alert.id)
    listed = (await client.get("/api/alerts")).json()
    assert [row["id"] for row in listed if row["kind"] == "run_failed"] == [alert_id]

    await session.execute(
        update(ForecastRun)
        .where(ForecastRun.id == uuid.UUID(again.json()["id"]))
        .values(status=RunStatus.COMPLETED)
    )
    await session.commit()
    await _evaluate(session)
    assert await _open(session, AlertKind.RUN_FAILED) == []
    history = (await client.get("/api/alerts", params={"include_resolved": True})).json()
    assert any(row["id"] == alert_id and row["resolved_at"] for row in history)


async def test_a_run_is_scored_when_its_dataset_reaches_new_periods(
    session: AsyncSession,
) -> None:
    cutoff = _months()[-(WITHHELD + 1)]
    dataset_id = await _dataset(session, _rows_through(cutoff), "Through the cutoff")
    run_id = await _run_on(session, dataset_id)

    assert await automation_service.score_new_actuals() == 0, "nothing reaches the horizon yet"

    await _publish_everything(session, dataset_id)
    assert await automation_service.score_new_actuals() == 1
    assert await automation_service.score_new_actuals() == 0, "the same data scores once"

    session.expire_all()
    run = await session.get(ForecastRun, run_id)
    assert run is not None and run.scored_periods == HORIZON
    assert run.scored_dataset_id == dataset_id and run.scored_version_id is not None
    assert run.actuals_feed_id is not None


async def test_sustained_drift_raises_a_warning_until_a_newer_forecast_replaces_it(
    session: AsyncSession,
) -> None:
    cutoff = _months()[-(WITHHELD + 1)]
    dataset_id = await _dataset(session, _rows_through(cutoff), "Through the cutoff")
    run_id = await _run_on(session, dataset_id)
    inflated = await _dataset(session, _scaled(DRIFT_FACTOR), "Inflated actuals")
    card = await scoring_service.score_run(session, run_id, dataset_id=inflated)
    await session.commit()
    assert card.scored_periods >= settings.drift_alert_periods and card.is_drifted

    await _evaluate(session)
    (alert,) = await _open(session, AlertKind.DRIFT)
    assert alert.severity is AlertSeverity.WARNING and alert.run_id == run_id
    assert "below actuals" in alert.message and "wMAPE" in alert.message

    newer = await forecast_service.create_run(session, dataset_id=dataset_id, horizon=HORIZON)
    newer.status = RunStatus.COMPLETED
    await session.commit()
    await _evaluate(session)
    assert await _open(session, AlertKind.DRIFT) == []


async def test_a_sync_that_needs_review_or_keeps_failing_is_a_stale_input(
    client: AsyncClient, session: AsyncSession
) -> None:
    _source("stale.csv", _rows(12))
    await _connected(client, "stale.csv", sync={"interval_minutes": 60, "cursor_column": "date"})
    sync = await session.scalar(select(ConnectorSync))
    assert sync is not None

    await _evaluate(session)
    assert await _open(session, AlertKind.STALE_INPUT) == []

    sync.state = SyncState.NEEDS_REVIEW
    sync.review_reason = "The source no longer has 'revenue'."
    await session.commit()
    await _evaluate(session)
    (review,) = await _open(session, AlertKind.STALE_INPUT)
    assert review.severity is AlertSeverity.WARNING
    assert review.message == "The source no longer has 'revenue'."

    sync.state = SyncState.FAILING
    sync.consecutive_failures = settings.alert_sync_failures
    sync.last_error = "Connection refused."
    await session.commit()
    await _evaluate(session)
    (failing,) = await _open(session, AlertKind.STALE_INPUT)
    assert failing.id == review.id, "one sync, one open alert"
    assert failing.severity is AlertSeverity.CRITICAL and "Connection refused." in failing.message

    sync.state = SyncState.HEALTHY
    sync.consecutive_failures = 0
    sync.last_success_at = utcnow() - timedelta(hours=4)
    await session.commit()
    await _evaluate(session)
    (overdue,) = await _open(session, AlertKind.STALE_INPUT)
    assert "every 60 minutes" in overdue.message

    sync.last_success_at = utcnow()
    await session.commit()
    await _evaluate(session)
    assert await _open(session, AlertKind.STALE_INPUT) == []


async def test_an_automated_plan_on_old_data_is_a_stale_input(
    session: AsyncSession,
    dispatched: list[uuid.UUID],  # noqa: F811
) -> None:
    dataset_id = await _dataset(session, generate_rows(), "Panel")
    manual = await _plan(session, dataset_id, first=RunStatus.COMPLETED)
    automated = await _plan(session, dataset_id, interval_minutes=1440, first=RunStatus.COMPLETED)

    await _evaluate(session)
    (stale,) = await _open(session, AlertKind.STALE_INPUT)
    assert stale.subject_id == automated != manual
    assert f"ends on {_months()[-1].isoformat()[:7]}" in stale.message


async def test_new_alerts_are_mailed_when_mail_is_set_up(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "alert_emails_raw", "ops@example.com, planner@example.com")
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_from", "forecasts@example.com")
    dataset_id = await _dataset(session, generate_rows(), "Panel")
    await _failed_run(session, dataset_id)

    await _evaluate(session)
    await _evaluate(session)

    (mail,) = list(await session.scalars(select(MailOutbox)))
    assert mail.recipients == "ops@example.com, planner@example.com"
    assert mail.subject == "[Forecast alert] 'Quarter close' failed"
    assert "out of memory" in mail.body_text


async def test_acknowledging_an_unknown_alert_is_not_found(client: AsyncClient) -> None:
    response = await client.post(f"/api/alerts/{uuid.uuid4()}/acknowledge")
    assert response.status_code == 404
