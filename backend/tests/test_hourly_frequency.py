from __future__ import annotations

import math
from datetime import date, datetime, timedelta

import duckdb
import numpy as np
import polars as pl
import pytest
from httpx import AsyncClient

from app.datasets.coercion import parse_dates
from app.datasets.queries import DATE_TRUNC_PART
from app.forecasting.engine import ForecastInput, SeriesInput, run_forecast
from app.forecasting.frequency import (
    add_periods,
    infer_cadence,
    period_end,
    period_is_settled,
    period_start,
    periods_per_year,
)
from app.models.entities import Period
from app.models.enums import ForecastFrequency
from app.schema.canonical import CanonicalConfig, assert_canonical, to_canonical
from app.schema.contract import DS, SERIES_ID, Y

HOURLY = ForecastFrequency.HOURLY
START = datetime(2024, 3, 1)


def _hours(count: int) -> list[datetime]:
    return [START + timedelta(hours=i) for i in range(count)]


def test_an_hour_steps_one_hour_and_starts_on_the_hour() -> None:
    assert add_periods(datetime(2024, 3, 1, 23), 2, HOURLY) == datetime(2024, 3, 2, 1)
    assert add_periods(date(2024, 3, 1), 5, HOURLY) == datetime(2024, 3, 1, 5)
    assert period_start(datetime(2024, 3, 1, 14, 45), HOURLY) == datetime(2024, 3, 1, 14)
    assert period_end(datetime(2024, 3, 1, 14, 45), HOURLY) == datetime(2024, 3, 1, 14)
    assert period_is_settled(datetime(2024, 3, 1, 13), datetime(2024, 3, 1, 13, 30), HOURLY)
    assert not period_is_settled(datetime(2024, 3, 1, 15), datetime(2024, 3, 1, 14), HOURLY)
    assert periods_per_year(HOURLY) > 8000


def test_other_frequencies_still_step_by_whole_days() -> None:
    daily = ForecastFrequency.DAILY
    assert add_periods(date(2024, 3, 1), 2, daily) == date(2024, 3, 3)
    assert period_start(datetime(2024, 3, 1, 14), daily) == date(2024, 3, 1)


def test_one_row_an_hour_is_detected_as_hourly() -> None:
    assert infer_cadence(_hours(96)).frequency is HOURLY


def test_daily_rows_at_a_fixed_time_are_still_daily() -> None:
    days = [datetime(2024, 1, 1, 9, 30) + timedelta(days=i) for i in range(60)]
    assert infer_cadence(days).frequency is ForecastFrequency.DAILY


@pytest.mark.parametrize(
    ("values", "day_first"),
    [
        ([moment.isoformat() for moment in _hours(48)], False),
        ([moment.strftime("%Y-%m-%d %H:%M") for moment in _hours(48)], False),
        ([moment.strftime("%d/%m/%Y %H:%M") for moment in _hours(48)], True),
        ([moment.isoformat() + "Z" for moment in _hours(48)], False),
    ],
)
def test_text_timestamps_keep_their_hours(values: list[str], day_first: bool) -> None:
    parsed = parse_dates(pl.Series("when", values), day_first=day_first, name_suggests_date=True)

    assert parsed is not None
    assert isinstance(parsed.values.dtype, pl.Datetime)
    assert parsed.values.to_list()[:2] == [START, START + timedelta(hours=1)]


def test_dates_without_hours_are_still_read_as_dates() -> None:
    values = [f"2024-01-{day:02d}" for day in range(1, 29)]
    parsed = parse_dates(pl.Series("when", values), name_suggests_date=True)

    assert parsed is not None
    assert parsed.values.dtype == pl.Date


def test_rows_inside_an_hour_roll_up_to_that_hour() -> None:
    frame = pl.DataFrame(
        {
            "when": [
                datetime(2024, 3, 1, 9, 5),
                datetime(2024, 3, 1, 9, 50),
                datetime(2024, 3, 1, 10, 15),
            ],
            "load": [1.0, 2.0, 4.0],
        }
    )
    config = CanonicalConfig(date_col="when", target_col="load", frequency=HOURLY)
    canonical = to_canonical(frame, config).sort(DS)

    assert_canonical(canonical)
    assert canonical[DS].to_list() == [datetime(2024, 3, 1, 9), datetime(2024, 3, 1, 10)]
    assert canonical[Y].to_list() == [3.0, 4.0]
    assert canonical[SERIES_ID].n_unique() == 1


def test_an_hourly_history_forecasts_the_hours_ahead() -> None:
    periods = _hours(24 * 21)
    hours = np.arange(len(periods))
    values = list(100.0 + 20.0 * np.sin(2 * np.pi * hours / 24) + 0.05 * hours)

    output = run_forecast(
        ForecastInput(
            series=SeriesInput(periods=periods, values=values),
            frequency=HOURLY,
            horizon=12,
        )
    )

    last = periods[-1]
    assert output.forecast_periods == [last + timedelta(hours=i) for i in range(1, 13)]
    assert all(math.isfinite(value) for value in output.point_forecast)


def test_a_stored_period_keeps_its_hour_and_a_day_stays_a_day() -> None:
    column = Period()

    stored = column.process_bind_param(datetime(2024, 3, 1, 14), None)
    assert column.process_result_value(stored, None) == datetime(2024, 3, 1, 14)

    stored = column.process_bind_param(date(2024, 3, 1), None)
    assert stored == datetime(2024, 3, 1)
    assert column.process_result_value(stored, None) == date(2024, 3, 1)
    assert column.process_result_value(None, None) is None


def _hourly_csv(days: int = 21) -> bytes:
    lines = ["timestamp,region,load"]
    for region, base in (("north", 100.0), ("south", 60.0)):
        for i, moment in enumerate(_hours(24 * days)):
            value = base + 20.0 * math.sin(2 * math.pi * moment.hour / 24) + 0.02 * i
            lines.append(f"{moment.strftime('%Y-%m-%d %H:%M')},{region},{value:.3f}")
    return ("\n".join(lines) + "\n").encode()


async def _hourly_run(client: AsyncClient) -> dict:
    response = await client.post(
        "/api/datasets/upload",
        files={"file": ("hourly.csv", _hourly_csv(), "text/csv")},
    )
    assert response.status_code == 201, response.text
    dataset = response.json()["dataset"]
    assert dataset["frequency"] == "hourly"

    run = await client.post(
        "/api/forecasts/run",
        json={"dataset_id": dataset["id"], "region_column": "region", "horizon": 24},
    )
    assert run.status_code == 202, run.text
    run_id = run.json()["id"]

    async with client.stream("GET", f"/api/forecasts/{run_id}/events") as stream:
        async for _ in stream.aiter_lines():
            pass

    detail = await client.get(f"/api/forecasts/{run_id}")
    assert detail.json()["status"] == "completed", detail.json().get("error_message")
    return detail.json()


async def test_an_hourly_file_runs_end_to_end_with_hours_kept(client: AsyncClient) -> None:
    run = await _hourly_run(client)

    assert run["frequency"] == "hourly"
    assert run["forecast_start"] == "2024-03-22T00:00:00"
    assert run["forecast_end"] == "2024-03-22T23:00:00"

    points = (await client.get(f"/api/forecasts/{run['id']}/points")).json()
    ahead = points["points"][points["boundary_index"] :]
    assert len(ahead) == 24
    assert [point["period"][11:16] for point in ahead[:3]] == ["00:00", "01:00", "02:00"]

    summary = await client.get("/api/dashboard/summary")
    assert summary.status_code == 200, summary.text

    for fmt in ("csv", "pdf"):
        export = await client.get(f"/api/exports/{run['id']}?format={fmt}")
        assert export.status_code == 200, export.text
    csv_text = (await client.get(f"/api/exports/{run['id']}?format=csv")).content
    assert b"2024-03-22T00:00:00" in csv_text and b"2024-03-22T01:00:00" in csv_text


async def test_every_view_of_an_hourly_run_answers(client: AsyncClient) -> None:
    run = await _hourly_run(client)
    run_id = run["id"]

    for path in (
        f"/api/forecasts/{run_id}/metrics",
        f"/api/forecasts/{run_id}/series",
        f"/api/forecasts/{run_id}/diagnostics",
        f"/api/forecasts/{run_id}/accuracy",
        f"/api/forecasts/{run_id}/scenarios",
        "/api/dashboard/summary",
        "/api/dashboard/breakdown?column=region",
        "/api/forecasts/monitoring",
        "/api/forecasts/accuracy/headline",
        "/api/dashboard/decision",
        "/api/dashboard/drivers",
    ):
        response = await client.get(path)
        assert response.status_code == 200, (path, response.text)

    scored = await client.post(f"/api/forecasts/{run_id}/score", json={})
    assert scored.status_code < 500, scored.text


@pytest.mark.parametrize(
    "moment",
    [datetime(2024, 3, 1, 0, 0), datetime(2024, 3, 1, 14, 59, 59), datetime(2024, 12, 31, 23, 30)],
)
def test_python_and_duckdb_agree_on_which_hour_a_moment_is_in(moment: datetime) -> None:
    with duckdb.connect(database=":memory:") as connection:
        row = connection.execute(
            f"SELECT date_trunc('{DATE_TRUNC_PART[HOURLY]}', TIMESTAMP '{moment.isoformat()}')"
        ).fetchone()

    assert row is not None
    assert period_start(moment, HOURLY) == row[0]
