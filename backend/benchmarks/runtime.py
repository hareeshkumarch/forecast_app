from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import time
from datetime import date, timedelta

import numpy as np

from app.core.config import settings
from app.forecasting.availability import prophet_availability
from app.forecasting.engine import ForecastInput, SeriesInput, run_forecast
from app.models.enums import ForecastFrequency, ModelKind

SEED = 20261209
DAYS = 3 * 365
HORIZON = 28
HARDWARE_CLASS = "4 vCPU / 16 GB x86-64 (a standard GitHub-hosted ubuntu-latest runner)"
MEMBERS_NOTE = "sum of its members' fits, not its own"


def daily_series() -> tuple[list[date], list[float]]:
    rng = np.random.default_rng(SEED)
    t = np.arange(DAYS)
    values = (
        400.0
        + 0.15 * t
        + 60.0 * np.sin(2 * np.pi * t / 7)
        + 90.0 * np.sin(2 * np.pi * t / 365.25)
        + rng.normal(0.0, 25.0, DAYS)
    )
    start = date(2023, 1, 2)
    return [start + timedelta(days=i) for i in range(DAYS)], [float(v) for v in values]


def run() -> dict[str, object]:
    periods, values = daily_series()
    started = time.perf_counter()
    output = run_forecast(
        ForecastInput(
            series=SeriesInput(periods=periods, values=values),
            frequency=ForecastFrequency.DAILY,
            horizon=HORIZON,
        )
    )
    total = time.perf_counter() - started

    return {
        "configuration": {
            "seed": SEED,
            "observations": DAYS,
            "frequency": "daily",
            "horizon": HORIZON,
            "max_folds": settings.forecast_max_folds,
            "model_concurrency": settings.forecast_model_concurrency,
            "candidate_workers": settings.forecast_candidate_workers,
            "candidate_budget_seconds": settings.forecast_candidate_budget_seconds,
            "fit_budget_seconds": settings.forecast_fit_budget_seconds,
            "prophet_available": prophet_availability().available,
        },
        "hardware": {
            "stated_class": HARDWARE_CLASS,
            "cpus": os.cpu_count(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "selected_model": output.selected_model.value,
        "total_seconds": round(total, 2),
        "candidates": [
            {
                "model": row["model"],
                "fit_seconds": row["fit_seconds"],
                "folds": row["folds"],
                "folds_planned": row["folds_planned"],
                "folds_failed": row["folds_failed"],
                "folds_unconverged": row["folds_unconverged"],
                "stopped_by_budget": row["stopped_by_budget"],
                "seconds_are_members_total": row["model"] == ModelKind.ENSEMBLE.value,
            }
            for row in output.candidates
        ],
    }


def limit_seconds() -> float:
    return settings.forecast_fit_budget_seconds + settings.forecast_candidate_budget_seconds


def _render(report: dict[str, object]) -> str:
    config = report["configuration"]
    hardware = report["hardware"]
    assert isinstance(config, dict) and isinstance(hardware, dict)
    lines = [
        f"daily series: {config['observations']} days, horizon {config['horizon']}, "
        f"seed {config['seed']}, folds <= {config['max_folds']}",
        f"budgets: {config['candidate_budget_seconds']}s per model, "
        f"{config['fit_budget_seconds']}s per run   prophet "
        f"{'available' if config['prophet_available'] else 'unavailable'}",
        f"hardware: {hardware['cpus']} CPUs {hardware['machine']}; stated class "
        f"{hardware['stated_class']}",
        "",
        f"{'model':20} {'seconds':>8} {'folds':>7} {'failed':>7} {'unconv':>7}  stopped",
    ]
    candidates = report["candidates"]
    assert isinstance(candidates, list)
    for row in candidates:
        stopped = "yes" if row["stopped_by_budget"] else ""
        note = f"{stopped:3}  {MEMBERS_NOTE}" if row["seconds_are_members_total"] else stopped
        lines.append(
            f"{row['model']:20} {row['fit_seconds']:8.2f} "
            f"{row['folds']:>3}/{row['folds_planned']:<3} {row['folds_failed']:7} "
            f"{row['folds_unconverged']:7}  {note}"
        )
    lines += [
        "",
        f"selected {report['selected_model']}, whole run {report['total_seconds']}s "
        f"(limit {limit_seconds():.0f}s)",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Time one fixed daily series through the full engine and fail when the run "
            "takes longer than its fitting budget plus one model's allowance."
        )
    )
    parser.add_argument("--json", action="store_true", help="emit the report as JSON")
    args = parser.parse_args()

    report = run()
    print(json.dumps(report, indent=2) if args.json else _render(report))
    total = report["total_seconds"]
    assert isinstance(total, float)
    return 0 if total <= limit_seconds() else 1


if __name__ == "__main__":
    sys.exit(main())
