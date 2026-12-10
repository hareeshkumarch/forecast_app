from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl
import pytest

from app.datasets import queries
from app.datasets.queries import GroupedSeries, aggregate_grouped
from app.forecasting.frequency import comparison_window
from app.models.enums import ForecastFrequency, MeasureAggregation
from benchmarks import grouped

WEEKLY = ForecastFrequency.WEEKLY
START = date(2024, 1, 1)
WEEKS = 30
GROUPS = ["region", "sku"]


def _write(tmp_path: Path, rows: list[tuple[date, str | None, str, float]]) -> Path:
    frame = pl.DataFrame(
        {
            "day": [row[0] for row in rows],
            "region": [row[1] for row in rows],
            "sku": [row[2] for row in rows],
            "units": [row[3] for row in rows],
        },
        schema={"day": pl.Date, "region": pl.Utf8, "sku": pl.Utf8, "units": pl.Float64},
    )
    path = tmp_path / "panel.parquet"
    frame.write_parquet(path)
    return path


def _panel(tmp_path: Path) -> Path:
    rng = np.random.default_rng(94)
    rows: list[tuple[date, str | None, str, float]] = []
    for region_index, region in enumerate(["North", "South", "East", None]):
        for sku_index in range(8):
            for week in range((region_index + sku_index) % 6, WEEKS):
                if (week + sku_index) % 9 == 0:
                    continue
                for _ in range(int(rng.integers(1, 4))):
                    day = START + timedelta(weeks=week, days=int(rng.integers(0, 7)))
                    amount = round(float(rng.gamma(2.0, 7.0 + sku_index)), 2)
                    rows.append((day, region, f"SKU-{sku_index}", amount))
    shuffled = [rows[index] for index in rng.permutation(len(rows))]
    return _write(tmp_path, shuffled)


def _query_once(
    path: Path, aggregation: MeasureAggregation, max_series: int, window: int | None
) -> tuple[list[tuple[Any, ...]], dict[str, np.ndarray]]:
    sql, params = queries.grouped_sql(
        path,
        "day",
        "units",
        GROUPS,
        WEEKLY,
        window=window,
        max_series=max_series,
        start=None,
        end=None,
        aggregation=aggregation,
    )
    ordered = "SELECT * FROM grouped ORDER BY pooled, k0, k1, period"
    with queries.connect() as connection:
        connection.execute(f"CREATE TABLE grouped AS {sql}", params)
        return connection.execute(ordered).fetchall(), connection.execute(ordered).fetchnumpy()


def _row_by_row(rows: list[tuple[Any, ...]], window: int | None) -> list[GroupedSeries]:
    if not rows:
        return []

    depth = len(GROUPS)
    observed: dict[tuple[tuple[str, ...], bool], dict[date, float]] = {}
    observations: dict[tuple[tuple[str, ...], bool], dict[date, int]] = {}
    pooled_counts: dict[tuple[tuple[str, ...], bool], int] = {}
    for row in rows:
        bucket = (tuple(str(value) for value in row[:depth]), bool(row[depth + 2]))
        stamp = row[depth]
        period = stamp.date() if isinstance(stamp, datetime) else stamp
        observed.setdefault(bucket, {})[period] = float(row[depth + 1] or 0.0)
        observations.setdefault(bucket, {})[period] = int(row[depth + 4] or 0)
        pooled_counts[bucket] = int(row[depth + 3] or 0)

    calendar = sorted({period for series in observed.values() for period in series})
    span = window or comparison_window(WEEKLY, len(calendar))
    current_window = calendar[-span:]
    prior_window = calendar[-2 * span : -span]
    series = [
        GroupedSeries(
            key=dict(zip(GROUPS, key, strict=True)),
            label=queries.POOLED_LABEL if pooled else queries.SERIES_LABEL_SEPARATOR.join(key),
            periods=list(calendar),
            values=[by_period.get(period, queries.NOT_REPORTED) for period in calendar],
            current_total=sum(by_period.get(period, 0.0) for period in current_window),
            prior_total=(
                sum(by_period.get(period, 0.0) for period in prior_window) if prior_window else None
            ),
            pooled_from=pooled_counts[(key, pooled)],
            counts=[observations[(key, pooled)].get(period, 0) for period in calendar],
        )
        for (key, pooled), by_period in observed.items()
    ]
    series.sort(key=lambda item: (item.pooled_from > 0, -item.current_total, item.label))
    return series


def _same(left: float, right: float) -> bool:
    return left == right or (math.isnan(left) and math.isnan(right))


def _assert_identical(actual: list[GroupedSeries], expected: list[GroupedSeries]) -> None:
    assert [series.key for series in actual] == [series.key for series in expected]
    for got, want in zip(actual, expected, strict=True):
        assert got.label == want.label
        assert got.periods == want.periods
        assert all(isinstance(period, date) for period in got.periods)
        assert len(got.values) == len(want.values)
        assert all(_same(a, b) for a, b in zip(got.values, want.values, strict=True))
        assert got.counts == want.counts
        assert got.current_total == want.current_total
        assert got.prior_total == want.prior_total
        assert got.pooled_from == want.pooled_from


@pytest.mark.parametrize("aggregation", list(MeasureAggregation))
@pytest.mark.parametrize("max_series", [500, 10, 1])
@pytest.mark.parametrize("window", [None, 4, 100])
def test_columnar_assembly_matches_the_row_by_row_result(
    tmp_path: Path, aggregation: MeasureAggregation, max_series: int, window: int | None
) -> None:
    rows, columns = _query_once(_panel(tmp_path), aggregation, max_series, window)

    actual = queries.assemble_grouped(columns, GROUPS, WEEKLY, window)

    assert actual
    assert any(item.pooled_from for item in actual) is (max_series < 32)
    _assert_identical(actual, _row_by_row(rows, window))


def test_a_missing_period_is_not_reported_while_a_zero_stays_zero(tmp_path: Path) -> None:
    rows = [
        (START, "North", "A", 5.0),
        (START + timedelta(weeks=1), "North", "A", 0.0),
        (START + timedelta(weeks=3), "North", "A", 4.0),
        (START + timedelta(weeks=2), "South", "B", 1.0),
        (START + timedelta(weeks=2, days=3), "South", "B", 2.0),
    ]
    path = _write(tmp_path, rows)

    series = {
        item.label: item
        for item in aggregate_grouped(path, "day", "units", ["region", "sku"], WEEKLY)
    }

    north = series["North · A"]
    assert north.values[:2] == [5.0, 0.0]
    assert math.isnan(north.values[2])
    assert north.values[3] == 4.0
    assert north.counts == [1, 1, 0, 1]
    south = series["South · B"]
    assert [math.isnan(value) for value in south.values] == [True, True, False, True]
    assert south.values[2] == 3.0
    assert south.counts == [0, 0, 2, 0]


def test_every_series_runs_oldest_to_newest_on_one_calendar(tmp_path: Path) -> None:
    path = _panel(tmp_path)

    series = aggregate_grouped(path, "day", "units", ["region", "sku"], WEEKLY)

    calendar = series[0].periods
    assert calendar == sorted(calendar)
    assert len(set(calendar)) == len(calendar)
    assert all(item.periods == calendar for item in series)
    assert all(period.weekday() == 0 for period in calendar)


def test_keys_stay_whole_when_labels_would_collide(tmp_path: Path) -> None:
    rows = [
        (START, "a · b", "c", 1.0),
        (START, "a", "b · c", 2.0),
        (START, None, "c", 3.0),
    ]
    path = _write(tmp_path, rows)

    series = aggregate_grouped(path, "day", "units", ["region", "sku"], WEEKLY)

    assert sorted((item.key["region"], item.key["sku"]) for item in series) == [
        ("(none)", "c"),
        ("a", "b · c"),
        ("a · b", "c"),
    ]
    assert sorted(item.values[0] for item in series) == [1.0, 2.0, 3.0]


def test_totals_cover_the_comparison_windows(tmp_path: Path) -> None:
    north = [(START + timedelta(weeks=week), "North", "A", float(week + 1)) for week in range(8)]
    north.remove((START + timedelta(weeks=5), "North", "A", 6.0))
    south = [(START + timedelta(weeks=week), "South", "B", 1.0) for week in range(8)]
    path = _write(tmp_path, north + south)

    windowed = aggregate_grouped(path, "day", "units", ["region", "sku"], WEEKLY, window_periods=3)
    series = next(item for item in windowed if item.label == "North · A")
    assert series.current_total == 7.0 + 8.0
    assert series.prior_total == 3.0 + 4.0 + 5.0

    whole = aggregate_grouped(path, "day", "units", ["region", "sku"], WEEKLY, window_periods=20)
    series = next(item for item in whole if item.label == "North · A")
    assert series.current_total == sum(row[3] for row in north)
    assert series.prior_total is None


def test_groups_beyond_the_limit_are_pooled_apart_from_a_literal_others_key(
    tmp_path: Path,
) -> None:
    literal = queries.POOLED_KEY
    rows = [(START + timedelta(weeks=week), literal, literal, 50.0) for week in range(2)]
    rows += [(START, "North", f"SKU-{n}", float(10 - n)) for n in range(6)]
    rows += [(START + timedelta(weeks=1), "North", f"SKU-{n}", float(6 - n)) for n in range(6)]
    path = _write(tmp_path, rows)

    series = aggregate_grouped(path, "day", "units", ["region", "sku"], WEEKLY, max_series=2)

    assert [item.label for item in series] == [f"{literal} · {literal}", queries.POOLED_LABEL]
    kept, pooled = series
    assert kept.key == pooled.key == {"region": literal, "sku": literal}
    assert kept.pooled_from == 0
    assert kept.values == [50.0, 50.0]
    assert kept.counts == [1, 1]
    assert pooled.pooled_from == 6
    assert pooled.values == [10.0 + 9.0 + 8.0 + 7.0 + 6.0 + 5.0, 6.0 + 5.0 + 4.0 + 3.0 + 2.0 + 1.0]
    assert pooled.counts == [6, 6]


def test_a_query_with_no_rows_assembles_nothing(tmp_path: Path) -> None:
    path = _write(tmp_path, [(START, "North", "A", 1.0)])

    assert (
        aggregate_grouped(
            path, "day", "units", ["region", "sku"], WEEKLY, start=START + timedelta(weeks=4)
        )
        == []
    )


def test_the_benchmark_reports_each_stage_of_the_grouped_query(tmp_path: Path) -> None:
    path = tmp_path / "grouped.parquet"
    grouped.write_fixture(path, 5_000)

    report = grouped.benchmark(path, runs=2)

    assert set(report["stages"]) == {"execute", "fetch", "assemble", "total"}
    assert report["configuration"]["rows"] == 5_000
