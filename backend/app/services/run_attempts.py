from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import Awaitable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, update

from app.core import metrics
from app.core.config import settings
from app.core.logging import get_logger, log_context
from app.database.base import utcnow
from app.database.session import session_scope
from app.models.entities import (
    ForecastRun,
)
from app.models.enums import (
    RunStatus,
)
from app.services import (
    audit_service,
)
from app.services.job_runner import ProgressEvent, as_utc, publish_progress

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Attempt:
    run_id: uuid.UUID
    token: str | None


_attempt: ContextVar[Attempt | None] = ContextVar("forecast_attempt", default=None)


_held: dict[uuid.UUID, Attempt] = {}


def _ours(run_id: uuid.UUID) -> Attempt | None:
    attempt = _attempt.get()
    if attempt is None or attempt.run_id != run_id or attempt.token is None:
        return None
    return attempt


def _fence(run_id: uuid.UUID) -> list[Any]:
    attempt = _ours(run_id)
    return [] if attempt is None else [ForecastRun.claim_token == attempt.token]


def still_ours(run: ForecastRun) -> bool:
    attempt = _ours(run.id)
    return run.status is RunStatus.RUNNING and (attempt is None or run.claim_token == attempt.token)


def attempt_token(run_id: uuid.UUID) -> str | None:
    attempt = _ours(run_id)
    return None if attempt is None else attempt.token


def _last_sign_of_life() -> Any:
    return func.coalesce(ForecastRun.heartbeat_at, ForecastRun.updated_at)


def _stale_before(now: datetime) -> datetime:
    return now - timedelta(seconds=settings.run_stale_after_seconds)


async def claim_attempt(run_id: uuid.UUID) -> Attempt | None:
    now = utcnow()
    token = str(uuid.uuid4())
    async with session_scope() as session:
        result = await session.execute(
            update(ForecastRun)
            .where(
                ForecastRun.id == run_id,
                or_(
                    ForecastRun.status == RunStatus.PENDING,
                    and_(
                        ForecastRun.status == RunStatus.RUNNING,
                        _last_sign_of_life() < _stale_before(now),
                        ForecastRun.attempt < settings.forecast_max_attempts,
                    ),
                ),
            )
            .values(
                status=RunStatus.RUNNING,
                attempt=ForecastRun.attempt + 1,
                claim_token=token,
                heartbeat_at=now,
                updated_at=now,
            )
            .returning(ForecastRun.attempt)
        )
        number = result.scalar_one_or_none()

    if number is None:
        return None
    logger.info(
        "Forecast run %s claimed for attempt %d",
        run_id,
        number,
        extra={"event": "run_started", "run_id": run_id, "attempt": number},
    )
    return Attempt(run_id, token)


async def beat(run_id: uuid.UUID, token: str) -> bool:
    async with session_scope() as session:
        result = await session.execute(
            update(ForecastRun)
            .where(
                ForecastRun.id == run_id,
                ForecastRun.status == RunStatus.RUNNING,
                ForecastRun.claim_token == token,
            )
            .values(heartbeat_at=utcnow(), updated_at=ForecastRun.updated_at)
            .returning(ForecastRun.id)
        )
        return result.first() is not None


async def _keep_alive(attempt: Attempt) -> None:
    if attempt.token is None:
        return
    while True:
        await asyncio.sleep(settings.forecast_heartbeat_seconds)
        try:
            alive = await beat(attempt.run_id, attempt.token)
        except Exception:
            logger.warning(
                "Could not record that run %s is still going", attempt.run_id, exc_info=True
            )
            continue
        if not alive:
            return


async def run_attempt(attempt: Attempt, work: Awaitable[RunStatus]) -> RunStatus:
    with log_context(run_id=attempt.run_id):
        context = _attempt.set(attempt)
        _held[attempt.run_id] = attempt
        keeping_alive = asyncio.create_task(
            _keep_alive(attempt), name=f"heartbeat-{attempt.run_id}"
        )
        try:
            return await work
        except Exception as exc:
            logger.exception("Forecast run %s failed", attempt.run_id)
            await mark_failed(attempt.run_id, exc)
            return RunStatus.FAILED
        finally:
            keeping_alive.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await keeping_alive
            if _held.get(attempt.run_id) is attempt:
                _held.pop(attempt.run_id, None)
            _attempt.reset(context)
            await audit_service.record_run_finish(attempt.run_id)


def _requeued(now: datetime) -> dict[str, Any]:
    return {
        "status": RunStatus.PENDING,
        "claim_token": None,
        "dispatched_at": None,
        "progress": 0.0,
        "stage": "requeued",
        "updated_at": now,
    }


async def _announce_requeue(run_id: uuid.UUID) -> None:
    from app.services.progress_relay import forget_progress

    await forget_progress(run_id)
    publish_progress(
        ProgressEvent(
            run_id=run_id,
            status=RunStatus.PENDING,
            progress=0.0,
            stage="requeued",
            message="Forecast queued again after an interruption.",
        )
    )


async def release_held_attempts() -> int:
    released: list[uuid.UUID] = []
    now = utcnow()
    async with session_scope() as session:
        for attempt in list(_held.values()):
            if attempt.token is None:
                continue
            result = await session.execute(
                update(ForecastRun)
                .where(
                    ForecastRun.id == attempt.run_id,
                    ForecastRun.status == RunStatus.RUNNING,
                    ForecastRun.claim_token == attempt.token,
                )
                .values(**_requeued(now), attempt=ForecastRun.attempt - 1)
                .returning(ForecastRun.id)
            )
            released.extend(result.scalars())
    for run_id in released:
        await _announce_requeue(run_id)
    return len(released)


def _record_terminal(
    status: RunStatus,
    *,
    started_at: datetime | None,
    finished_at: datetime | None,
    label: str | None = None,
) -> float | None:
    metrics.forecast_runs.inc(status=label or status.value)
    if started_at is None or finished_at is None:
        return None
    elapsed = (as_utc(finished_at) - as_utc(started_at)).total_seconds()
    if elapsed < 0:
        return None
    metrics.forecast_run_seconds.observe(elapsed)
    return elapsed


async def complete_run(run_id: uuid.UUID) -> bool:
    now = utcnow()
    async with session_scope() as session:
        result = await session.execute(
            update(ForecastRun)
            .where(
                ForecastRun.id == run_id,
                ForecastRun.status.in_((RunStatus.PENDING, RunStatus.RUNNING)),
                *_fence(run_id),
            )
            .values(
                status=RunStatus.COMPLETED,
                progress=1.0,
                stage="complete",
                completed_at=now,
                updated_at=now,
            )
            .returning(ForecastRun.selected_model, ForecastRun.started_at)
        )
        row = result.first()

    if row is None:
        return False
    selected = row[0].value if row[0] else None
    elapsed = _record_terminal(RunStatus.COMPLETED, started_at=row[1], finished_at=now)
    logger.info(
        "Forecast run %s completed%s with %s",
        run_id,
        "" if elapsed is None else f" in {elapsed:.1f}s",
        selected or "no single model",
        extra={
            "event": "run_completed",
            "run_id": run_id,
            "duration_s": None if elapsed is None else round(elapsed, 1),
            "model": selected,
        },
    )

    publish_progress(
        ProgressEvent(
            run_id=run_id,
            status=RunStatus.COMPLETED,
            progress=1.0,
            stage="complete",
            message="Forecast complete.",
            selected_model=selected,
        )
    )
    return True


async def mark_failed(run_id: uuid.UUID, exc: Exception) -> None:
    message = getattr(exc, "message", None) or str(exc) or type(exc).__name__
    recorded = False
    elapsed: float | None = None

    try:
        async with session_scope() as session:
            now = utcnow()
            result = await session.execute(
                update(ForecastRun)
                .where(
                    ForecastRun.id == run_id,
                    ForecastRun.status.in_((RunStatus.PENDING, RunStatus.RUNNING)),
                    *_fence(run_id),
                )
                .values(
                    status=RunStatus.FAILED,
                    progress=1.0,
                    stage="failed",
                    error_message=message[:2000],
                    completed_at=now,
                    updated_at=now,
                )
                .returning(ForecastRun.id, ForecastRun.started_at)
            )
            row = result.first()
            recorded = row is not None
            if row is not None:
                elapsed = _record_terminal(RunStatus.FAILED, started_at=row[1], finished_at=now)
    except Exception:
        logger.exception("Could not record failure for run %s", run_id)

    if not recorded:
        return

    logger.error(
        "Forecast run %s failed%s: %s",
        run_id,
        "" if elapsed is None else f" after {elapsed:.1f}s",
        message,
        extra={
            "event": "run_failed",
            "run_id": run_id,
            "duration_s": None if elapsed is None else round(elapsed, 1),
            "error": message[:500],
        },
    )
    publish_progress(
        ProgressEvent(
            run_id=run_id,
            status=RunStatus.FAILED,
            progress=1.0,
            stage="failed",
            message="Forecast failed.",
            error=message,
        )
    )
