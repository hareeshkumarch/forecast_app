from __future__ import annotations

import csv
import io
import uuid
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl
import pytest
from dateutil.relativedelta import relativedelta
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ValidationError
from app.datasets.queries import POOLED_LABEL, aggregate_grouped, aggregate_segments
from app.forecasting.engine import LeafFit, SegmentInput, assemble_grouped
from app.models.entities import ForecastSeries, RegionalForecast
from app.models.enums import ForecastFrequency, MeasureAggregation, RunStatus, SeriesStatus
from app.schemas.forecast import SeriesRow
from app.services import breakdown_service, dataset_service, forecast_service

MONTHS = 36
HORIZON = 3
START = date(2022, 1, 1)


def _months(count: int) -> list[date]:
    return [START + relativedelta(months=index) for index in range(count)]


def _leaf(
    label: str, level: float, per_period: int, *, months: int = 12, window: int = 6
) -> SegmentInput:
    values = [level] * months
    return SegmentInput(
        label=label,
        current_total=level * window,
        prior_total=level * window,
        series=values[-window:],
        periods=_months(months),
        values=values,
        key={"region": label},
        counts=[per_period] * months,
    )


def _fit(label: str, forecast: float) -> LeafFit:
    return LeafFit(label=label, forecast=[forecast] * HORIZON)


def _by_label(results) -> dict[str, object]:
    return {row.label: row for row in results}


def test_averages_of_equal_groups_are_left_at_their_level() -> None:
    leaves = [_leaf("North", 20.0, 5), _leaf("South", 20.0, 5)]

    results = _by_label(
        assemble_grouped(
            leaves,
            [_fit("North", 20.0), _fit("South", 20.0)],
            ["region"],
            np.full(HORIZON, 20.0),
            MeasureAggregation.MEAN,
        )
    )

    assert results["North"].forecast == pytest.approx([20.0] * HORIZON)
    assert results["South"].forecast == pytest.approx([20.0] * HORIZON)
    assert results["Total"].forecast == pytest.approx([20.0] * HORIZON)


def test_averages_of_unequal_groups_are_weighted_by_how_much_each_reports() -> None:
    leaves = [_leaf("Small", 10.0, 1), _leaf("Large", 30.0, 3)]

    results = _by_label(
        assemble_grouped(
            leaves,
            [_fit("Small", 10.0), _fit("Large", 30.0)],
            ["region"],
            np.full(HORIZON, 25.0),
            MeasureAggregation.MEAN,
        )
    )

    assert results["Small"].forecast == pytest.approx([10.0] * HORIZON)
    assert results["Large"].forecast == pytest.approx([30.0] * HORIZON)
    assert results["Total"].forecast == pytest.approx([25.0] * HORIZON)


def test_averages_are_reconciled_to_the_total_in_proportion() -> None:
    leaves = [_leaf("Small", 10.0, 1), _leaf("Large", 30.0, 3)]

    results = _by_label(
        assemble_grouped(
            leaves,
            [_fit("Small", 12.0), _fit("Large", 33.0)],
            ["region"],
            np.full(HORIZON, 25.0),
            MeasureAggregation.MEAN,
        )
    )

    small = np.asarray(results["Small"].forecast)
    large = np.asarray(results["Large"].forecast)
    assert (small * 1 + large * 3) / 4 == pytest.approx([25.0] * HORIZON)
    assert large / small == pytest.approx([33.0 / 12.0] * HORIZON)


def test_an_averaged_group_without_a_model_sits_at_its_usual_level() -> None:
    leaves = [_leaf("Small", 10.0, 1), _leaf("Large", 30.0, 3)]

    results = _by_label(
        assemble_grouped(
            leaves,
            [_fit("Large", 30.0), LeafFit(label="Small", blocked_reason="too short")],
            ["region"],
            np.full(HORIZON, 25.0),
            MeasureAggregation.MEAN,
        )
    )

    assert results["Small"].forecast == pytest.approx([10.0] * HORIZON)
    assert results["Large"].forecast == pytest.approx([30.0] * HORIZON)


def test_the_history_of_an_averaged_parent_is_weighted_too() -> None:
    leaves = [_leaf("Small", 10.0, 1), _leaf("Large", 30.0, 3)]

    total = _by_label(
        assemble_grouped(
            leaves,
            [_fit("Small", 10.0), _fit("Large", 30.0)],
            ["region"],
            np.full(HORIZON, 25.0),
            MeasureAggregation.MEAN,
        )
    )["Total"]

    assert total.history == pytest.approx([25.0] * 12)
    assert total.current_total == pytest.approx(25.0 * 6)
    assert total.prior_total == pytest.approx(25.0 * 6)


def test_sums_still_add_up_to_the_total() -> None:
    leaves = [_leaf("Small", 10.0, 1), _leaf("Large", 30.0, 3)]

    results = _by_label(
        assemble_grouped(
            leaves,
            [_fit("Small", 12.0), _fit("Large", 33.0)],
            ["region"],
            np.full(HORIZON, 50.0),
        )
    )

    combined = np.asarray(results["Small"].forecast) + np.asarray(results["Large"].forecast)
    assert combined == pytest.approx([50.0] * HORIZON)
    assert results["Total"].history == pytest.approx([40.0] * 12)
    assert results["Small"].share + results["Large"].share == pytest.approx(100.0)


def test_a_series_keeps_what_its_own_model_said_before_reconciliation() -> None:
    leaves = [_leaf("Small", 10.0, 1), _leaf("Large", 30.0, 3)]

    results = _by_label(
        assemble_grouped(
            leaves,
            [_fit("Small", 12.0), _fit("Large", 33.0)],
            ["region"],
            np.full(HORIZON, 50.0),
        )
    )

    assert results["Small"].model_forecast_total == pytest.approx(12.0 * HORIZON)
    assert results["Large"].model_forecast_total == pytest.approx(33.0 * HORIZON)
    assert results["Large"].forecast_total > results["Large"].model_forecast_total
    assert results["Total"].model_forecast_total is None, "no model of its own to report"


def test_a_series_row_says_how_far_reconciliation_moved_it() -> None:
    common = {
        "id": uuid.uuid4(),
        "parent_id": None,
        "level": 1,
        "key": {"region": "North"},
        "label": "North",
        "status": SeriesStatus.FORECAST,
        "blocked_reason": None,
        "model": None,
        "wmape": 10.0,
        "accuracy": 90.0,
        "accuracy_measured": True,
        "folds": 3,
        "current_total": 100.0,
        "prior_total": None,
        "share": 50.0,
    }

    moved = SeriesRow(**common, forecast_total=110.0, model_forecast_total=100.0)
    inherited = SeriesRow(**common, forecast_total=110.0)

    assert moved.reconciliation_shift == pytest.approx(10.0)
    assert inherited.reconciliation_shift is None


def _rates_parquet(tmp_path: Path, groups: dict[str, tuple[float, int]], months: int = 6) -> Path:
    periods, regions, rates = [], [], []
    for month in _months(months):
        for region, (level, rows) in groups.items():
            for _ in range(rows):
                periods.append(month)
                regions.append(region)
                rates.append(level)
    path = tmp_path / "rates.parquet"
    pl.DataFrame({"period": periods, "region": regions, "rate": rates}).write_parquet(path)
    return path


def test_pooled_groups_of_an_average_are_a_weighted_average(tmp_path: Path) -> None:
    path = _rates_parquet(tmp_path, {"A": (50.0, 4), "B": (10.0, 1), "C": (30.0, 3)})

    series = aggregate_grouped(
        path,
        "period",
        "rate",
        ["region"],
        ForecastFrequency.MONTHLY,
        max_series=2,
        aggregation=MeasureAggregation.MEAN,
    )

    pooled = next(item for item in series if item.label == POOLED_LABEL)
    assert pooled.values == pytest.approx([(10.0 * 1 + 30.0 * 3) / 4] * 6)
    assert pooled.counts == [4] * 6
    kept = next(item for item in series if item.label != POOLED_LABEL)
    assert kept.counts == [4] * 6


def test_pooled_segments_of_an_average_are_a_weighted_average(tmp_path: Path) -> None:
    groups = {f"R{index:02d}": (float(index), index) for index in range(1, 6)}
    path = _rates_parquet(tmp_path, groups)

    segments = aggregate_segments(
        path,
        "period",
        "rate",
        "region",
        ForecastFrequency.MONTHLY,
        max_segments=3,
        aggregation=MeasureAggregation.MEAN,
    )

    pooled = next(item for item in segments if item.label == POOLED_LABEL)
    tail = [(1.0, 1), (2.0, 2), (3.0, 3)]
    expected = sum(level * rows for level, rows in tail) / sum(rows for _, rows in tail)
    assert pooled.values == pytest.approx([expected] * 6)
    assert pooled.counts == [6] * 6


def _rates_csv(groups: dict[str, tuple[float, int]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["order_date", "region", "channel", "conversion_rate"])
    for index, month in enumerate(_months(MONTHS)):
        wobble = 0.2 if index % 2 else -0.2
        for region, (level, rows) in groups.items():
            for row in range(rows):
                channel = "store" if row % 2 else "web"
                writer.writerow([month.isoformat(), region, channel, level + wobble])
    return buffer.getvalue().encode("utf-8")


async def _rate_dataset(session: AsyncSession) -> uuid.UUID:
    dataset, _ = await dataset_service.create_from_upload(
        session, _rates_csv({"Small": (10.0, 1), "Large": (30.0, 3)}), "rates.csv", name="rates"
    )
    await session.commit()
    return dataset.id


async def _completed(session: AsyncSession, **fields: object) -> uuid.UUID:
    run = await forecast_service.create_run(
        session,
        dataset_id=await _rate_dataset(session),
        name="rates",
        time_column="order_date",
        target_column="conversion_rate",
        aggregation=MeasureAggregation.MEAN,
        horizon=HORIZON,
        max_folds=1,
        **fields,  # type: ignore[arg-type]
    )
    run_id = run.id
    await session.commit()
    assert await forecast_service.execute_run(run_id) is RunStatus.COMPLETED
    session.expire_all()
    return run_id


async def test_a_grouped_rate_keeps_each_group_at_its_own_level(session: AsyncSession) -> None:
    run_id = await _completed(session, group_by=["region"])

    rows = {
        row.label: row
        for row in (
            await session.scalars(select(ForecastSeries).where(ForecastSeries.run_id == run_id))
        ).all()
    }

    assert rows["Small"].forecast_total / HORIZON == pytest.approx(10.0, rel=0.1)
    assert rows["Large"].forecast_total / HORIZON == pytest.approx(30.0, rel=0.1)
    assert rows["Total"].forecast_total / HORIZON == pytest.approx(25.0, rel=0.1)
    assert rows["Small"].model_forecast_total is not None
    assert rows["Total"].model_forecast_total is None


async def test_a_rate_split_by_region_keeps_each_region_at_its_own_level(
    session: AsyncSession,
) -> None:
    run_id = await _completed(session, region_column="region")

    regions = {
        row.region: row.forecast_value
        for row in (
            await session.scalars(select(RegionalForecast).where(RegionalForecast.run_id == run_id))
        ).all()
    }

    assert regions["Small"] / HORIZON == pytest.approx(10.0, rel=0.1)
    assert regions["Large"] / HORIZON == pytest.approx(30.0, rel=0.1)


@pytest.mark.parametrize(
    "aggregation",
    [
        MeasureAggregation.MEDIAN,
        MeasureAggregation.LAST,
        MeasureAggregation.MIN,
        MeasureAggregation.MAX,
    ],
)
@pytest.mark.parametrize("split", [{"group_by": ["region"]}, {"region_column": "region"}])
async def test_a_measure_that_does_not_combine_cannot_be_split(
    session: AsyncSession, aggregation: MeasureAggregation, split: dict[str, object]
) -> None:
    dataset_id = await _rate_dataset(session)

    with pytest.raises(ValidationError, match="cannot be split by 'region'"):
        await forecast_service.create_run(
            session,
            dataset_id=dataset_id,
            time_column="order_date",
            target_column="conversion_rate",
            aggregation=aggregation,
            horizon=HORIZON,
            **split,  # type: ignore[arg-type]
        )


async def test_a_measure_that_does_not_combine_is_not_split_by_guesswork(
    session: AsyncSession,
) -> None:
    run = await forecast_service.create_run(
        session,
        dataset_id=await _rate_dataset(session),
        time_column="order_date",
        target_column="conversion_rate",
        aggregation=MeasureAggregation.MEDIAN,
        horizon=HORIZON,
    )

    assert run.region_column is None
    assert run.category_column is None


async def test_an_averaged_breakdown_reports_each_group_at_its_own_level(
    session: AsyncSession,
) -> None:
    run_id = await _completed(session, group_by=["region"])
    run = await forecast_service.get_run(session, run_id)

    breakdown = await breakdown_service.build(session, run, "region")

    rows = {row.label: row for row in breakdown.rows}
    assert rows["Small"].forecast / HORIZON == pytest.approx(10.0, rel=0.1)
    assert rows["Large"].forecast / HORIZON == pytest.approx(30.0, rel=0.1)
    assert breakdown.total / HORIZON == pytest.approx(25.0, rel=0.1)
    assert rows["Small"].share + rows["Large"].share == pytest.approx(100.0, abs=0.05)
    assert rows["Large"].share > 70.0, "the larger group carries most of the average's weight"


async def test_an_averaged_grain_is_only_broken_down_where_it_was_weighted(
    session: AsyncSession,
) -> None:
    run_id = await _completed(session, group_by=["region", "channel"])
    run = await forecast_service.get_run(session, run_id)

    from_series = [
        ref.column
        for ref in await breakdown_service.available(session, run)
        if ref.source == breakdown_service.FROM_SERIES
    ]

    assert from_series == ["region"], "channel cuts across regions and has no weighted roll-up"
