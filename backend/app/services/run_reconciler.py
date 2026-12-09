from __future__ import annotations

import asyncio
import contextlib

from app.core.config import settings
from app.core.logging import get_logger
from app.services import forecast_service

logger = get_logger(__name__)


class RunReconciler:
    def __init__(self) -> None:
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is not None:
            return
        self._task = asyncio.create_task(self._run(), name="run-reconciler")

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
                report = await forecast_service.reconcile_runs()
                if report:
                    logger.info(
                        "Forecast runs reconciled: %d handed to a worker, %d queued again after "
                        "going quiet, %d failed after their last attempt, %d never reached a "
                        "worker.",
                        report.delivered,
                        report.requeued,
                        report.abandoned,
                        report.undeliverable,
                    )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("Reconciling forecast runs failed; will try again", exc_info=True)
            await asyncio.sleep(settings.forecast_reconcile_seconds)


reconciler = RunReconciler()
