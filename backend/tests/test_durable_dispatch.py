from __future__ import annotations

import asyncio
import csv
import io
import uuid
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, settings
from app.core.workspace import DEFAULT_WORKSPACE_ID
from app.database.base import utcnow
from app.database.sample_data import HEADERS, generate_rows
from app.database.session import SessionFactory, session_scope
from app.models.entities import ForecastPoint, ForecastRun, ModelCandidate
from app.models.enums import RunStatus
from app.services import dataset_service, forecast_service, series_service
from app.workers import tasks

UNREACHABLE_BROKER = "redis://127.0.0.1:1/0"


def _csv() -> bytes:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(HEADERS), lineterminator="\n")
    writer.writeheader()
    writer.writerows(generate_rows())  # type: ignore[arg-type]
    return buffer.getvalue().encode("utf-8")


async def _dataset(session: AsyncSession) -> uuid.UUID:
    dataset, _ = await dataset_service.create_from_upload(
        session, _csv(), "durable.csv", name="durable"
    )
    await session.commit()
    return dataset.id


async def _queued_run(session: AsyncSession) -> uuid.UUID:
    run = await forecast_service.create_run(
        session, dataset_id=await _dataset(session), name="durable", horizon=3, max_folds=1
    )
    await session.commit()
    return run.id


async def _state(run_id: uuid.UUID) -> ForecastRun:
    async with SessionFactory() as session:
        run = await session.get(ForecastRun, run_id)
        assert run is not None
        return run


async def _age(run_id: uuid.UUID, seconds: float, *columns: str) -> None:
    past = utcnow() - timedelta(seconds=seconds)
    async with session_scope() as session:
        await session.execute(
            update(ForecastRun)
            .where(ForecastRun.id == run_id)
            .values(updated_at=past, **dict.fromkeys(columns, past))
        )


async def _settled(run_id: uuid.UUID) -> ForecastRun:
    await asyncio.gather(*forecast_service.in_flight())
    for _ in range(200):
        run = await _state(run_id)
        if run.status in (RunStatus.COMPLETED, RunStatus.FAILED):
            return run
        await asyncio.sleep(0.05)
    raise AssertionError(f"run {run_id} never finished")


@pytest.fixture
def instant_runs(monkeypatch) -> None:
    async def complete(run_id: uuid.UUID) -> RunStatus:
        completed = await forecast_service.complete_run(run_id)
        return RunStatus.COMPLETED if completed else RunStatus.FAILED

    monkeypatch.setattr(forecast_service, "_execute", complete)


class Broker:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.up = True

    def apply_async(
        self, *, args: list[Any], kwargs: dict[str, Any], task_id: str
    ) -> SimpleNamespace:
        if not self.up:
            raise ConnectionError("broker down")
        assert args[0] == task_id
        assert kwargs == {"workspace_id": str(DEFAULT_WORKSPACE_ID)}
        self.sent.append(task_id)
        return SimpleNamespace(id=task_id)


@pytest.fixture
def broker(monkeypatch) -> Broker:
    fake = Broker()
    monkeypatch.setattr(settings, "celery_broker_url", UNREACHABLE_BROKER)
    monkeypatch.setattr(tasks.run_forecast_task, "apply_async", fake.apply_async)
    return fake


async def test_a_duplicate_delivery_runs_the_forecast_once(session: AsyncSession) -> None:
    run_id = await _queued_run(session)

    first, second = await asyncio.gather(
        forecast_service.execute_run(run_id), forecast_service.execute_run(run_id)
    )

    assert sorted([first, second], key=str) == sorted(
        [RunStatus.COMPLETED, RunStatus.RUNNING], key=str
    ), "one delivery runs the forecast, the other sees it already claimed"
    run = await _state(run_id)
    assert run.status is RunStatus.COMPLETED
    assert run.attempt == 1

    async with SessionFactory() as reader:
        repeated_points = await reader.scalar(
            select(func.count()).select_from(
                select(ForecastPoint.period, ForecastPoint.kind)
                .where(ForecastPoint.run_id == run_id)
                .group_by(ForecastPoint.period, ForecastPoint.kind, ForecastPoint.series_id)
                .having(func.count() > 1)
                .subquery()
            )
        )
        repeated_candidates = await reader.scalar(
            select(func.count()).select_from(
                select(ModelCandidate.model)
                .where(ModelCandidate.run_id == run_id)
                .group_by(ModelCandidate.model)
                .having(func.count() > 1)
                .subquery()
            )
        )
    assert repeated_points == 0
    assert repeated_candidates == 0


async def test_a_delivery_after_the_run_finished_changes_nothing(
    session: AsyncSession, instant_runs
) -> None:
    run_id = await _queued_run(session)
    assert await forecast_service.execute_run(run_id) is RunStatus.COMPLETED
    finished = await _state(run_id)

    assert await forecast_service.execute_run(run_id) is RunStatus.COMPLETED

    again = await _state(run_id)
    assert again.attempt == 1
    assert again.completed_at == finished.completed_at
    assert again.claim_token == finished.claim_token


async def test_a_live_attempt_is_not_taken_over(session: AsyncSession) -> None:
    run_id = await _queued_run(session)
    held = await forecast_service.claim_attempt(run_id)
    assert held is not None

    assert await forecast_service.execute_run(run_id) is RunStatus.RUNNING
    assert await forecast_service.claim_attempt(run_id) is None

    run = await _state(run_id)
    assert run.attempt == 1
    assert run.claim_token == held.token


async def test_a_run_committed_but_never_handed_over_is_delivered(
    session: AsyncSession, instant_runs
) -> None:
    run_id = await _queued_run(session)
    await _age(run_id, forecast_service.UNDELIVERED_GRACE_SECONDS + 5)

    report = await forecast_service.reconcile_runs()

    assert report.delivered == 1
    assert (await _state(run_id)).dispatched_at is not None
    assert (await _settled(run_id)).status is RunStatus.COMPLETED


async def test_a_run_its_request_is_still_handing_over_is_left_alone(
    session: AsyncSession, instant_runs
) -> None:
    run_id = await _queued_run(session)

    report = await forecast_service.reconcile_runs()

    assert not report
    assert (await _state(run_id)).status is RunStatus.PENDING


async def test_a_refusing_broker_leaves_the_run_queued_for_redelivery(
    client: AsyncClient, session: AsyncSession, broker: Broker
) -> None:
    dataset_id = await _dataset(session)
    broker.up = False

    response = await client.post(
        "/api/forecasts/run", json={"dataset_id": str(dataset_id), "horizon": 3, "max_folds": 1}
    )

    assert response.status_code == 202, response.text
    run_id = uuid.UUID(response.json()["id"])
    waiting = await _state(run_id)
    assert waiting.status is RunStatus.PENDING
    assert waiting.dispatched_at is None

    broker.up = True
    await _age(run_id, forecast_service.UNDELIVERED_GRACE_SECONDS + 5)

    report = await forecast_service.reconcile_runs()

    assert report.delivered == 1
    assert broker.sent == [str(run_id)]
    delivered = await _state(run_id)
    assert delivered.status is RunStatus.PENDING
    assert delivered.task_id == str(run_id)
    assert delivered.dispatched_at is not None


async def test_a_run_no_broker_will_take_fails_after_the_deadline(
    session: AsyncSession, broker: Broker
) -> None:
    run_id = await _queued_run(session)
    broker.up = False
    await _age(run_id, settings.forecast_dispatch_deadline_seconds + 5)

    report = await forecast_service.reconcile_runs()

    assert report.undeliverable == 1
    run = await _state(run_id)
    assert run.status is RunStatus.FAILED
    assert "could not be handed to a worker" in (run.error_message or "")


async def test_a_queued_message_is_not_resent_while_it_waits_in_the_broker(
    session: AsyncSession, broker: Broker
) -> None:
    run_id = await _queued_run(session)
    await forecast_service.dispatch_run(session, await session.get(ForecastRun, run_id))
    await _age(run_id, forecast_service.UNDELIVERED_GRACE_SECONDS + 5)

    assert not await forecast_service.reconcile_runs()
    assert broker.sent == [str(run_id)]


async def test_an_attempt_that_went_quiet_is_queued_again_and_finishes(
    session: AsyncSession, instant_runs
) -> None:
    run_id = await _queued_run(session)
    assert await forecast_service.claim_attempt(run_id) is not None
    await _age(run_id, settings.run_stale_after_seconds + 5, "heartbeat_at")

    report = await forecast_service.reconcile_runs()

    assert report.requeued == 1
    assert report.delivered == 1
    run = await _settled(run_id)
    assert run.status is RunStatus.COMPLETED
    assert run.attempt == 2


async def test_a_redelivered_message_takes_over_a_quiet_attempt(
    session: AsyncSession, instant_runs
) -> None:
    run_id = await _queued_run(session)
    assert await forecast_service.claim_attempt(run_id) is not None
    await _age(run_id, settings.run_stale_after_seconds + 5, "heartbeat_at")

    assert await forecast_service.execute_run(run_id) is RunStatus.COMPLETED
    assert (await _state(run_id)).attempt == 2


async def test_a_superseded_attempt_cannot_write(session: AsyncSession, instant_runs) -> None:
    run_id = await _queued_run(session)
    superseded = await forecast_service.claim_attempt(run_id)
    assert superseded is not None
    await _age(run_id, settings.run_stale_after_seconds + 5, "heartbeat_at")
    current = await forecast_service.claim_attempt(run_id)
    assert current is not None

    async def late_writes() -> RunStatus:
        assert not await forecast_service.checkpoint_progress(run_id, 0.5, "fitting", "late")
        assert not await forecast_service.complete_run(run_id)
        await forecast_service.mark_failed(run_id, RuntimeError("late failure"))
        async with session_scope() as reader:
            assert not forecast_service.still_ours(await reader.get(ForecastRun, run_id))
        return RunStatus.FAILED

    await forecast_service.run_attempt(superseded, late_writes())

    run = await _state(run_id)
    assert run.status is RunStatus.RUNNING
    assert run.claim_token == current.token
    assert run.error_message is None

    assert (
        await forecast_service.run_attempt(current, forecast_service._execute(run_id))
        is RunStatus.COMPLETED
    )


async def test_an_attempt_that_raises_fails_only_its_own_run(session: AsyncSession) -> None:
    run_id = await _queued_run(session)
    attempt = await forecast_service.claim_attempt(run_id)
    assert attempt is not None

    async def explode() -> RunStatus:
        raise RuntimeError("model exploded")

    assert await forecast_service.run_attempt(attempt, explode()) is RunStatus.FAILED
    run = await _state(run_id)
    assert run.status is RunStatus.FAILED
    assert run.error_message == "model exploded"


async def test_the_last_attempt_going_quiet_fails_the_run(session: AsyncSession) -> None:
    run_id = await _queued_run(session)
    assert await forecast_service.claim_attempt(run_id) is not None
    async with session_scope() as writer:
        await writer.execute(
            update(ForecastRun)
            .where(ForecastRun.id == run_id)
            .values(attempt=settings.forecast_max_attempts)
        )
    await _age(run_id, settings.run_stale_after_seconds + 5, "heartbeat_at")

    assert await forecast_service.claim_attempt(run_id) is None
    report = await forecast_service.reconcile_runs()

    assert report.abandoned == 1
    run = await _state(run_id)
    assert run.status is RunStatus.FAILED
    assert run.stage == "interrupted"
    assert f"all {settings.forecast_max_attempts} attempts" in (run.error_message or "")


async def test_a_live_attempt_keeps_reporting_in(session: AsyncSession, monkeypatch) -> None:
    monkeypatch.setattr(settings, "forecast_heartbeat_seconds", 0.05)
    run_id = await _queued_run(session)
    attempt = await forecast_service.claim_attempt(run_id)
    assert attempt is not None
    await _age(run_id, 600, "heartbeat_at")
    before = await _state(run_id)

    async def work() -> RunStatus:
        await asyncio.sleep(0.4)
        return RunStatus.RUNNING

    await forecast_service.run_attempt(attempt, work())

    after = await _state(run_id)
    assert after.heartbeat_at > before.heartbeat_at
    assert after.updated_at == before.updated_at, "a heartbeat is not a change to the run"
    assert not await forecast_service.reconcile_runs()


async def test_shutting_down_hands_a_held_attempt_back(session: AsyncSession) -> None:
    run_id = await _queued_run(session)
    attempt = await forecast_service.claim_attempt(run_id)
    assert attempt is not None
    holding = asyncio.create_task(
        forecast_service.run_attempt(attempt, asyncio.sleep(3600, RunStatus.RUNNING))
    )
    await asyncio.sleep(0)

    assert await forecast_service.release_held_attempts() == 1

    run = await _state(run_id)
    assert run.status is RunStatus.PENDING
    assert run.attempt == 0, "a graceful hand-back does not use up an attempt"
    assert run.claim_token is None
    assert run.dispatched_at is None
    holding.cancel()
    with pytest.raises(asyncio.CancelledError):
        await holding


async def test_a_chunk_of_a_superseded_attempt_is_skipped(session: AsyncSession) -> None:
    run_id = await _queued_run(session)
    first = await forecast_service.claim_attempt(run_id)
    assert first is not None
    job = {"run_id": str(run_id), "attempt": first.token}

    assert await series_service.report_chunk_alive(job)

    await _age(run_id, settings.run_stale_after_seconds + 5, "heartbeat_at")
    assert await forecast_service.claim_attempt(run_id) is not None

    assert not await series_service.report_chunk_alive(job)
    assert await series_service.report_chunk_alive(
        {"run_id": str(run_id)}
    ), "a chunk queued before attempts were tracked still runs"


@pytest.mark.parametrize(
    ("overrides", "refused"),
    [
        ({"forecast_stale_after_seconds": 30, "forecast_heartbeat_seconds": 15}, True),
        ({"forecast_stale_after_seconds": 60, "forecast_heartbeat_seconds": 15}, False),
        (
            {
                "forecast_stale_after_seconds": 1_800,
                "forecast_task_time_limit": 1_800,
                "celery_broker_url": UNREACHABLE_BROKER,
            },
            True,
        ),
        (
            {
                "forecast_stale_after_seconds": 2_000,
                "forecast_task_time_limit": 1_800,
                "celery_broker_url": UNREACHABLE_BROKER,
            },
            False,
        ),
    ],
)
def test_a_staleness_window_that_would_double_run_is_refused(
    overrides: dict[str, Any], refused: bool
) -> None:
    if refused:
        with pytest.raises(ValidationError, match="FORECAST_STALE_AFTER_SECONDS"):
            Settings(**overrides)
    else:
        Settings(**overrides)


@pytest.mark.parametrize(
    ("broker_url", "expected"),
    [("", 120), (UNREACHABLE_BROKER, 1_800 + 300)],
)
def test_the_default_window_outlasts_what_an_attempt_can_take(
    broker_url: str, expected: int
) -> None:
    configured = Settings(celery_broker_url=broker_url, forecast_task_time_limit=1_800)

    assert configured.run_stale_after_seconds == expected
