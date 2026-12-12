from __future__ import annotations

import asyncio
import os
import queue

import pytest

import app.forecasting.warmup as warmup
from app.core.config import settings
from app.services import job_runner
from app.services.job_runner import ExecutorRegistry, WarmUp


def test_a_warm_up_reports_the_worker_and_how_long_it_took() -> None:
    report = job_runner._warm_up()

    assert report.pid == os.getpid()
    assert report.seconds > 0
    assert report.error is None


def test_a_warm_up_that_fails_is_reported_rather_than_raised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken() -> None:
        raise RuntimeError("no BLAS today")

    monkeypatch.setattr(warmup, "rehearse", broken)

    report = job_runner._warm_up()

    assert report.error == "RuntimeError: no BLAS today"


def test_a_report_reaches_the_registry_and_progress_still_reaches_the_bus(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    channel: queue.Queue[dict[str, object]] = queue.Queue()
    delivered: list[dict[str, object]] = []
    monkeypatch.setattr(job_runner, "_worker_channel", channel)
    monkeypatch.setattr(job_runner, "_deliver", delivered.append)
    registry = ExecutorRegistry()

    job_runner._report_warm_up(WarmUp(pid=41, seconds=1.5))
    registry._receive(channel.get_nowait())
    registry._receive({"run_id": "progress"})

    assert registry.warmups == {41: WarmUp(pid=41, seconds=1.5)}
    assert delivered == [{"run_id": "progress"}]


def test_a_worker_without_a_channel_keeps_its_report_to_itself(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(job_runner, "_worker_channel", None)

    job_runner._report_warm_up(WarmUp(pid=1, seconds=0.1))


async def test_every_worker_warms_up_and_a_job_sent_at_startup_still_finishes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "forecast_warmup", True)
    monkeypatch.setattr(settings, "forecast_workers", 2)
    registry = ExecutorRegistry()
    registry.start()
    try:
        first = await registry.run(os.getpid)
        for _ in range(2_400):
            if len(registry.warmups) == 2:
                break
            await asyncio.sleep(0.05)
    finally:
        registry.shutdown()

    assert isinstance(first, int) and first != os.getpid()
    assert len(registry.warmups) == 2
    assert all(report.error is None and report.seconds > 0 for report in registry.warmups.values())
    assert not registry.started


async def test_a_pool_without_warm_up_reports_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "forecast_warmup", False)
    registry = ExecutorRegistry()
    registry.start()
    try:
        assert isinstance(await registry.run(os.getpid), int)
    finally:
        registry.shutdown()

    assert registry.warmups == {}


async def test_readiness_says_how_many_workers_are_warm(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "forecast_warmup", True)
    monkeypatch.setattr(
        job_runner.executors,
        "warmups",
        {7: WarmUp(pid=7, seconds=1.0), 8: WarmUp(pid=8, seconds=0.4, error="RuntimeError: x")},
    )
    monkeypatch.setattr(job_runner.executors, "replaced", 0)
    monkeypatch.setattr(settings, "forecast_workers", 2)

    checks = (await client.get("/api/health/ready")).json()["checks"]

    workers = next(check for check in checks if check["name"] == "workers")
    assert workers["detail"] == "in-process pool, 1 of 2 warmed, 1 could not warm up"
