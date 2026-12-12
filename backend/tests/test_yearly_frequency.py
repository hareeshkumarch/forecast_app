from __future__ import annotations

import math
from datetime import date

import polars as pl

from app.forecasting.engine import ForecastInput, SeriesInput, run_forecast
from app.forecasting.frequency import (
    add_periods,
    comparison_window,
    infer_cadence,
    period_end,
    period_start,
    periods_per_year,
)
from app.models.enums import ForecastFrequency
from app.schema.canonical import CanonicalConfig, to_canonical
from app.schema.contract import DS, Y

YEARLY = ForecastFrequency.YEARLY


def test_a_year_steps_a_whole_year_and_starts_in_january() -> None:
    assert add_periods(date(2020, 1, 1), 3, YEARLY) == date(2023, 1, 1)
    assert add_periods(date(2024, 2, 29), 1, YEARLY) == date(2025, 2, 28)
    assert period_start(date(2024, 7, 15), YEARLY) == date(2024, 1, 1)
    assert period_end(date(2024, 7, 15), YEARLY) == date(2024, 12, 31)


def test_one_row_a_year_is_detected_as_yearly() -> None:
    years = [date(2010 + i, 1, 1) for i in range(12)]
    assert infer_cadence(years).frequency is YEARLY

    year_ends = [date(2010 + i, 12, 31) for i in range(12)]
    assert infer_cadence(year_ends).frequency is YEARLY


def test_a_year_compares_against_the_year_before() -> None:
    assert periods_per_year(YEARLY) == 1
    assert comparison_window(YEARLY, 10) == 1


def test_rows_inside_a_year_roll_up_to_that_year() -> None:
    frame = pl.DataFrame(
        {
            "when": [date(2023, 3, 1), date(2023, 9, 1), date(2024, 5, 1)],
            "sales": [10.0, 5.0, 7.0],
        }
    )
    config = CanonicalConfig(date_col="when", target_col="sales", frequency=YEARLY)
    canonical = to_canonical(frame, config).sort(DS)

    assert canonical[DS].to_list() == [date(2023, 1, 1), date(2024, 1, 1)]
    assert canonical[Y].to_list() == [15.0, 7.0]


def test_a_yearly_history_forecasts_the_years_ahead() -> None:
    periods = [date(2008 + i, 1, 1) for i in range(16)]
    values = [100.0 + 6.0 * i + (3.0 if i % 2 else -3.0) for i in range(16)]

    output = run_forecast(
        ForecastInput(
            series=SeriesInput(periods=periods, values=values),
            frequency=YEARLY,
            horizon=3,
        )
    )

    assert output.forecast_periods == [date(2024, 1, 1), date(2025, 1, 1), date(2026, 1, 1)]
    assert all(math.isfinite(value) for value in output.point_forecast)
    assert output.point_forecast[-1] > values[0]
