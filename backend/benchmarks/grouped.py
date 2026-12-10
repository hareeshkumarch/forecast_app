from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path

import duckdb
import numpy as np
import polars as pl

from app.datasets.queries import (
    aggregate_grouped,
    assemble_grouped,
    connect,
    grouped_sql,
    series_limit,
)
from app.models.enums import ForecastFrequency, MeasureAggregation

SEED = 20261210
ROWS = 1_000_000
WEEKS = 156
REGIONS = 10
SKUS = 20
GROUPS = ["region", "sku"]
WEEKLY = ForecastFrequency.WEEKLY
WARM_RUNS = 3


def write_fixture(path: Path, rows: int) -> None:
    rng = np.random.default_rng(SEED)
    weights = rng.pareto(1.5, REGIONS * SKUS) + 0.1
    group = rng.choice(REGIONS * SKUS, rows, p=weights / weights.sum())
    day = rng.integers(0, WEEKS * 7, rows)
    pl.DataFrame(
        {
            "order_date": np.datetime64("2023-01-02") + day.astype("timedelta64[D]"),
            "region": np.array([f"R{index:02d}" for index in range(REGIONS)])[group // SKUS],
            "sku": np.array([f"SKU{index:03d}" for index in range(SKUS)])[group % SKUS],
            "units": rng.gamma(2.0, 5.0, rows).round(2),
        }
    ).write_parquet(path, compression="zstd")


def staged(path: Path) -> tuple[dict[str, float], int, int]:
    sql, params = grouped_sql(
        path,
        "order_date",
        "units",
        GROUPS,
        WEEKLY,
        window=None,
        max_series=series_limit(None),
        start=None,
        end=None,
        aggregation=MeasureAggregation.SUM,
    )
    with connect() as connection:
        started = time.perf_counter()
        result = connection.execute(sql, params)
        executed = time.perf_counter()
        columns = result.fetchnumpy()
        fetched = time.perf_counter()
    series = assemble_grouped(columns, GROUPS, WEEKLY, None)
    assembled = time.perf_counter()
    stages = {
        "execute": executed - started,
        "fetch": fetched - executed,
        "assemble": assembled - fetched,
    }
    return stages, len(columns["pooled"]), len(series)


def end_to_end(path: Path) -> float:
    started = time.perf_counter()
    aggregate_grouped(path, "order_date", "units", GROUPS, WEEKLY, max_series=series_limit(None))
    return time.perf_counter() - started


def summary(seconds: list[float]) -> dict[str, float]:
    return {
        "median_ms": round(statistics.median(seconds) * 1000, 1),
        "p95_ms": round(statistics.quantiles(seconds, n=20, method="inclusive")[-1] * 1000, 1),
    }


def benchmark(path: Path, runs: int) -> dict[str, object]:
    for _ in range(WARM_RUNS):
        staged(path)
        end_to_end(path)

    timings: dict[str, list[float]] = {"execute": [], "fetch": [], "assemble": [], "total": []}
    shape = (0, 0)
    for _ in range(runs):
        stages, result_rows, series = staged(path)
        for name, seconds in stages.items():
            timings[name].append(seconds)
        timings["total"].append(end_to_end(path))
        shape = (result_rows, series)

    return {
        "configuration": {
            "rows": pl.scan_parquet(path).select(pl.len()).collect().item(),
            "weeks": WEEKS,
            "groups": REGIONS * SKUS,
            "result_rows": shape[0],
            "series": shape[1],
            "runs": runs,
            "warm_runs": WARM_RUNS,
            "cpu_count": os.cpu_count(),
            "duckdb": duckdb.__version__,
            "python": sys.version.split()[0],
            "platform": platform.platform(),
        },
        "stages": {name: summary(seconds) for name, seconds in timings.items()},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Grouped query latency by stage")
    parser.add_argument("--runs", type=int, default=9)
    parser.add_argument("--rows", type=int, default=ROWS)
    parser.add_argument("--fixture", type=Path, help="reuse or create this Parquet file")
    arguments = parser.parse_args()

    with tempfile.TemporaryDirectory() as scratch:
        path = arguments.fixture or Path(scratch) / "grouped.parquet"
        if not path.exists():
            write_fixture(path, arguments.rows)
        print(json.dumps(benchmark(path, arguments.runs), indent=2))


if __name__ == "__main__":
    main()
