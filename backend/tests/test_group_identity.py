from __future__ import annotations

import uuid
from datetime import date

import numpy as np
import polars as pl
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.forecasting.engine import LeafFit, SegmentInput, assemble_grouped
from app.forecasting.frequency import add_periods
from app.models.entities import ForecastPoint, ForecastSeries
from app.models.enums import ForecastFrequency, PointKind, RunStatus
from app.schema.canonical import CanonicalConfig, to_canonical
from app.schema.contract import DS, SERIES_ID, Y
from app.services import dataset_service, forecast_service, series_service

MONTHS = 24
LEFT = {"a": "A · B", "b": "C"}
RIGHT = {"a": "A", "b": "B · C"}


def _months() -> list[date]:
    return [
        add_periods(date(2023, 1, 1), step, ForecastFrequency.MONTHLY) for step in range(MONTHS)
    ]


def _csv() -> bytes:
    lines = ["month,a,b,sales"]
    for period in _months():
        lines.append(f"{period.isoformat()},{LEFT['a']},{LEFT['b']},99")
        lines.append(f"{period.isoformat()},{RIGHT['a']},{RIGHT['b']},10")
    return ("\n".join(lines) + "\n").encode("utf-8")


async def _grouped_run(session: AsyncSession) -> uuid.UUID:
    dataset, _profile = await dataset_service.create_from_upload(
        session, _csv(), "tuples.csv", name="Tuples"
    )
    dataset_id = dataset.id
    await session.commit()
    run = await forecast_service.create_run(
        session,
        dataset_id=dataset_id,
        time_column="month",
        target_column="sales",
        horizon=3,
        max_folds=1,
        group_by=["a", "b"],
    )
    run_id = run.id
    await session.commit()

    assert await forecast_service.execute_run(run_id) is RunStatus.COMPLETED
    session.expire_all()
    return run_id


async def test_two_tuples_that_read_alike_stay_two_series_with_their_own_numbers(
    session: AsyncSession,
) -> None:
    run_id = await _grouped_run(session)
    rows = list(
        (await session.execute(select(ForecastSeries).where(ForecastSeries.run_id == run_id)))
        .scalars()
        .all()
    )
    by_id = {row.id: row for row in rows}
    leaves = {tuple(row.key.values()): row for row in rows if row.level == 2}

    assert set(leaves) == {("A · B", "C"), ("A", "B · C")}
    assert leaves[("A · B", "C")].parent_id != leaves[("A", "B · C")].parent_id
    assert by_id[leaves[("A · B", "C")].parent_id].key == {"a": "A · B"}
    assert by_id[leaves[("A", "B · C")].parent_id].key == {"a": "A"}

    for identity, level in ((("A · B", "C"), 99.0), (("A", "B · C"), 10.0)):
        points = (
            await session.execute(
                select(ForecastPoint).where(ForecastPoint.series_id == leaves[identity].id)
            )
        ).scalars()
        actuals = [point.actual for point in points if point.kind is PointKind.ACTUAL]
        assert actuals and all(value == pytest.approx(level) for value in actuals)
        assert leaves[identity].forecast_total == pytest.approx(level * 3, rel=0.05)


def _leaf(key: dict[str, str], level: float) -> SegmentInput:
    values = [level] * 12
    return SegmentInput(
        label=" · ".join(key.values()),
        current_total=level * 6,
        prior_total=level * 6,
        series=values[-6:],
        periods=_months()[:12],
        values=values,
        key=key,
    )


def test_reconciliation_attributes_fits_by_their_key_not_their_label() -> None:
    leaves = [_leaf(LEFT, 99.0), _leaf(RIGHT, 10.0)]
    fits = [
        LeafFit(label="A · B · C", forecast=[10.0, 10.0], key=RIGHT),
        LeafFit(label="A · B · C", forecast=[99.0, 99.0], key=LEFT),
    ]

    results = assemble_grouped(leaves, fits, ["a", "b"], np.array([109.0, 109.0]))

    leaf_rows = {row.path: row for row in results if row.level == 2}
    assert leaf_rows[("A · B", "C")].forecast == pytest.approx([99.0, 99.0])
    assert leaf_rows[("A", "B · C")].forecast == pytest.approx([10.0, 10.0])
    assert leaf_rows[("A · B", "C")].parent_path == ("A · B",)
    assert leaf_rows[("A", "B · C")].parent_path == ("A",)


def test_a_group_named_like_the_total_is_still_its_own_row() -> None:
    leaves = [_leaf({"region": "Total"}, 30.0), _leaf({"region": "North"}, 70.0)]
    fits = [
        LeafFit(label="Total", forecast=[30.0], key={"region": "Total"}),
        LeafFit(label="North", forecast=[70.0], key={"region": "North"}),
    ]

    results = assemble_grouped(leaves, fits, ["region"], np.array([100.0]))

    assert {row.path for row in results if row.level == 1} == {("North",), ("Total",)}
    root = next(row for row in results if row.level == 0)
    named_total = next(row for row in results if row.path == ("Total",))
    assert root.forecast_total == pytest.approx(100.0)
    assert named_total.forecast_total == pytest.approx(30.0)
    assert named_total.parent_path == ()


def test_a_chunk_hands_back_the_key_it_was_given() -> None:
    returned = series_service.fit_chunk(
        [
            {
                "label": "A · B · C",
                "key": LEFT,
                "periods": [period.isoformat() for period in _months()],
                "values": [99.0] * MONTHS,
            }
        ],
        ForecastFrequency.MONTHLY,
        3,
        1,
        0.8,
    )
    blocked = series_service.blocked_chunk({"leaves": [{"label": "A · B · C", "key": RIGHT}]}, "x")

    assert LeafFit.from_dict(returned[0]).key == LEFT
    assert LeafFit.from_dict(blocked[0]).key == RIGHT


def test_coverage_keeps_the_two_tuples_apart() -> None:
    frame = pl.DataFrame(
        {
            "month": [date(2024, 1, 1)] * 2,
            "a": [LEFT["a"], RIGHT["a"]],
            "b": [LEFT["b"], RIGHT["b"]],
            "sales": [99.0, 10.0],
        }
    )

    canonical = to_canonical(
        frame, CanonicalConfig(date_col="month", target_col="sales", series_keys=["a", "b"])
    )

    assert canonical.height == 2
    assert canonical[SERIES_ID].n_unique() == 2
    assert sorted(canonical[Y].to_list()) == [10.0, 99.0]
    assert canonical[DS].n_unique() == 1


def test_a_single_key_keeps_its_value_as_written() -> None:
    frame = pl.DataFrame({"month": [date(2024, 1, 1)], "a": ["A · B"], "sales": [1.0]})

    canonical = to_canonical(
        frame, CanonicalConfig(date_col="month", target_col="sales", series_keys=["a"])
    )

    assert canonical[SERIES_ID].to_list() == ["A · B"]
