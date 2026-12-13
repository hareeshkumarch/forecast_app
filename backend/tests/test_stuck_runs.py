from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import time
import uuid
from collections.abc import AsyncIterator

import pytest

from app.core.config import settings
from app.services import job_runner
from app.services.job_runner import ExecutorRegistry, FitTimedOut, WorkerLost


def _sleep_then_answer(seconds: float) -> str:
    time.sleep(seconds)
    return "answered"


def _answer() -> str:
    return "answered"


def _kill_myself() -> None:
    os.kill(os.getpid(), getattr(signal, "SIGKILL", signal.SIGTERM))


@pytest.fixture
async def registry(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[ExecutorRegistry]:
    monkeypatch.setattr(settings, "forecast_warmup", False)
    monkeypatch.setattr(settings, "forecast_workers", 1)
    monkeypatch.setattr(job_runner, "scheduler", job_runner.Scheduler())
    pool = ExecutorRegistry()
    pool.start()
    yield pool
    pool.shutdown()


def test_killing_a_worker_ends_it_on_whichever_platform_this_is() -> None:
    worker = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        job_runner._kill_worker(worker.pid)
        worker.wait(timeout=15)
    finally:
        if worker.poll() is None:
            worker.kill()

    assert worker.poll() is not None


async def test_a_fit_past_the_limit_is_stopped_and_its_worker_replaced(
    registry: ExecutorRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "forecast_task_soft_time_limit", 1)

    with pytest.raises(FitTimedOut):
        await registry.run(_sleep_then_answer, 60)
    monkeypatch.setattr(settings, "forecast_task_soft_time_limit", 60)

    assert registry.replaced == 1
    assert await asyncio.wait_for(registry.run(_answer), 30) == "answered"


async def test_a_cancelled_run_frees_the_worker_for_the_next_one(
    registry: ExecutorRegistry,
) -> None:
    stuck = asyncio.ensure_future(registry.run_for(uuid.uuid4(), "model", _sleep_then_answer, 60))
    await asyncio.sleep(1)
    stuck.cancel()
    await asyncio.gather(stuck, return_exceptions=True)

    answer = await asyncio.wait_for(registry.run_for(uuid.uuid4(), "model", _answer), 30)

    assert answer == "answered"
    assert registry.replaced == 1


async def test_a_worker_that_dies_fails_its_run_and_the_pool_recovers(
    registry: ExecutorRegistry,
) -> None:
    with pytest.raises(WorkerLost):
        await registry.run(_kill_myself)

    assert await asyncio.wait_for(registry.run(_answer), 30) == "answered"
    assert await asyncio.wait_for(registry.run(_answer), 30) == "answered"
