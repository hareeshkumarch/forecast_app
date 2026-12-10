from __future__ import annotations

import asyncio
import contextlib
import uuid

from sqlalchemy import func, or_, select

from app.core.config import settings
from app.core.errors import AppError
from app.core.logging import get_logger
from app.database.session import session_scope
from app.models.entities import Dataset, ForecastRun
from app.models.enums import RunStatus
from app.services import (
    alert_service,
    lineage_service,
    plan_service,
    scoring_service,
    workspace_service,
)

logger = get_logger(__name__)

AUTO_SCORED = "auto_scored_version"


async def score_new_actuals() -> int:
    source_id = func.coalesce(ForecastRun.scored_dataset_id, ForecastRun.dataset_id)
    async with session_scope() as session:
        candidates = list(
            (
                await session.execute(
                    select(ForecastRun.id, Dataset.id)
                    .join(Dataset, Dataset.id == source_id)
                    .where(
                        ForecastRun.status == RunStatus.COMPLETED,
                        ForecastRun.forecast_start.is_not(None),
                        ForecastRun.scored_periods < ForecastRun.horizon,
                        Dataset.date_range_end >= ForecastRun.forecast_start,
                        or_(
                            ForecastRun.scored_through.is_(None),
                            Dataset.date_range_end > ForecastRun.scored_through,
                        ),
                    )
                    .order_by(ForecastRun.created_at.desc())
                    .limit(settings.automation_batch * 5)
                )
            ).all()
        )

    scored = 0
    for run_id, dataset_id in candidates:
        if scored >= settings.automation_batch:
            break
        scored += await _score(run_id, dataset_id)
    return scored


async def _score(run_id: uuid.UUID, dataset_id: uuid.UUID) -> bool:
    async with session_scope() as session:
        run = await session.get(ForecastRun, run_id)
        dataset = await session.get(Dataset, dataset_id)
        if run is None or dataset is None:
            return False
        version = await lineage_service.current_version(session, dataset)
        if version is None or version.id == run.scored_version_id:
            return False
        version_id = version.id
        if (run.options or {}).get(AUTO_SCORED) == str(version_id):
            return False

        scored = True
        try:
            async with session.begin_nested():
                await scoring_service.score_run(session, run_id, dataset_id=dataset_id)
        except Exception as error:
            if not isinstance(error, AppError):
                logger.warning("Scoring run %s automatically failed", run_id, exc_info=True)
            scored = False

        run = await session.get(ForecastRun, run_id, populate_existing=True)
        if run is not None and run.scored_version_id != version_id:
            run.options = {**(run.options or {}), AUTO_SCORED: str(version_id)}
        await session.commit()
        return scored


async def evaluate_alerts() -> alert_service.AlertPass:
    async with session_scope() as session:
        outcome = await alert_service.evaluate(session)
        await session.commit()
        return outcome


async def _pass() -> tuple[int, int, alert_service.AlertPass]:
    started = await plan_service.run_due()
    scored = await score_new_actuals()
    return started, scored, await evaluate_alerts()


async def run_once() -> None:
    passes = await workspace_service.across(_pass)
    started = sum(started for started, _scored, _outcome in passes)
    scored = sum(scored for _started, scored, _outcome in passes)
    opened = sum(len(outcome.opened) for _started, _scored, outcome in passes)
    resolved = sum(len(outcome.resolved) for _started, _scored, outcome in passes)
    if started or scored or opened or resolved:
        logger.info(
            "Automation: started %d planned forecast(s), scored %d run(s), opened %d alert(s), "
            "resolved %d.",
            started,
            scored,
            opened,
            resolved,
        )


class AutomationLoop:
    def __init__(self) -> None:
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is not None or not settings.automation_enabled:
            return
        self._task = asyncio.create_task(self._run(), name="forecast-automation")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    async def _run(self) -> None:
        while True:
            try:
                await run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("Forecast automation pass failed; will try again", exc_info=True)
            await asyncio.sleep(settings.automation_seconds)


automation_loop = AutomationLoop()
