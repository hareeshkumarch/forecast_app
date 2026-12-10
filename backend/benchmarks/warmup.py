from __future__ import annotations

import argparse
import asyncio
import json
import platform
import resource
import statistics
import sys
import time
from datetime import date

import numpy as np

from app.core.config import settings
from app.forecasting.engine import ForecastInput, SeriesInput, run_forecast
from app.forecasting.frequency import add_periods
from app.models.enums import ForecastFrequency
from app.services.job_runner import ExecutorRegistry

SEED = 20261210
WEEKS = 156
HORIZON = 9
FAST = ["naive", "seasonal_naive", "ets", "theta", "croston"]
RUNS = 3
WARM_UP_POLLS = 2_400


def fast_run() -> dict[str, float]:
    rng = np.random.default_rng(SEED)
    steps = np.arange(WEEKS)
    values = 100 + 10 * np.sin(2 * np.pi * steps / 52) + rng.normal(0, 3, WEEKS)
    started = time.perf_counter()
    run_forecast(
        ForecastInput(
            series=SeriesInput(
                periods=[
                    add_periods(date(2022, 1, 3), int(step), ForecastFrequency.WEEKLY)
                    for step in steps
                ],
                values=[float(value) for value in values],
            ),
            frequency=ForecastFrequency.WEEKLY,
            horizon=HORIZON,
            max_folds=3,
            model_options={"candidate_models": FAST},
        )
    )
    return {
        "fit_seconds": time.perf_counter() - started,
        "worker_peak_rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
    }


async def _timed(registry: ExecutorRegistry) -> dict[str, float]:
    started = time.perf_counter()
    inside = await registry.run(fast_run)
    return {"elapsed_seconds": time.perf_counter() - started, **inside}


async def scenario(*, warm: bool, wait_for_warm_up: bool) -> dict[str, object]:
    settings.forecast_warmup = warm
    registry = ExecutorRegistry()
    started = time.perf_counter()
    registry.start()
    if warm and wait_for_warm_up:
        for _ in range(WARM_UP_POLLS):
            if len(registry.warmups) >= settings.forecast_workers:
                break
            await asyncio.sleep(0.05)
    ready = time.perf_counter() - started
    try:
        runs = [await _timed(registry) for _ in range(RUNS)]
    finally:
        registry.shutdown()
    return {
        "warm_up": warm,
        "submitted": "after warm-up" if warm and wait_for_warm_up else "at startup",
        "startup_to_submit_seconds": round(ready, 3),
        "warm_ups": [
            {"pid": report.pid, "seconds": report.seconds, "error": report.error}
            for report in registry.warmups.values()
        ],
        "runs": [{key: round(value, 3) for key, value in run.items()} for run in runs],
    }


async def benchmark(repeats: int) -> dict[str, object]:
    cases = [
        {"warm": False, "wait_for_warm_up": False},
        {"warm": True, "wait_for_warm_up": False},
        {"warm": True, "wait_for_warm_up": True},
    ]
    results = []
    for case in cases:
        trials = [await scenario(**case) for _ in range(repeats)]
        first = [trial["runs"][0]["elapsed_seconds"] for trial in trials]  # type: ignore[index]
        results.append(
            {
                **{key: value for key, value in trials[0].items() if key != "runs"},
                "first_run_median_seconds": round(statistics.median(first), 3),
                "trials": [trial["runs"] for trial in trials],
            }
        )
    return {
        "configuration": {
            "weeks": WEEKS,
            "horizon": HORIZON,
            "candidates": FAST,
            "forecast_workers": settings.forecast_workers,
            "model_concurrency": settings.forecast_model_concurrency,
            "blas_threads": settings.forecast_blas_threads,
            "repeats": repeats,
            "python": sys.version.split()[0],
            "platform": platform.platform(),
        },
        "scenarios": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="First-forecast latency with and without warm-up")
    parser.add_argument("--repeats", type=int, default=3)
    arguments = parser.parse_args()
    print(json.dumps(asyncio.run(benchmark(arguments.repeats)), indent=2))


if __name__ == "__main__":
    main()
