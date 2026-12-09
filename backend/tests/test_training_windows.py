from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from app.forecasting.backtest import (
    BacktestPlan,
    plan_backtest,
    run_backtest,
    training_start,
    with_scheme,
)
from app.forecasting.engine import ForecastInput, SeriesInput, _preferred_policy, run_forecast
from app.forecasting.frequency import add_periods
from app.forecasting.models import Forecaster
from app.models.enums import ForecastFrequency, ModelKind

MONTHLY = ForecastFrequency.MONTHLY
DAILY = ForecastFrequency.DAILY
BY_ERROR = {"mae": 1.0}


def _calendar(n: int, frequency: ForecastFrequency = MONTHLY) -> list[date]:
    return [add_periods(date(2022, 1, 1), index, frequency) for index in range(n)]


class _Average(Forecaster):
    kind = ModelKind.NAIVE
    min_observations = 1

    def __init__(self) -> None:
        self._level = 0.0

    def fit(self, y, periods=None):  # type: ignore[no-untyped-def]
        self._level = float(np.mean(y))
        return self

    def predict(self, horizon, periods=None):  # type: ignore[no-untyped-def]
        return np.full(horizon, self._level)

    @property
    def params(self) -> dict[str, object]:
        return {}


def _trailing_wins(y: np.ndarray, *, window: int, first_cut: int) -> bool:
    expanding = BacktestPlan(
        scheme="expanding",
        horizon=3,
        cut_points=list(range(first_cut, y.size - 2, 3)),
        initial_train=window,
    )
    calendar = _calendar(y.size)

    def backtest(plan: BacktestPlan):  # type: ignore[no-untyped-def]
        return run_backtest(lambda _y, _p: _Average(), ModelKind.NAIVE, y, calendar, plan, MONTHLY)

    trailing = with_scheme(expanding, "rolling")
    return _preferred_policy(backtest(expanding), backtest(trailing), BY_ERROR) is not None


def test_the_production_fit_starts_where_the_validated_windows_did() -> None:
    expanding = BacktestPlan(scheme="expanding", horizon=3, cut_points=[24], initial_train=24)
    trailing = with_scheme(expanding, "rolling")

    assert training_start(expanding, 40) == 0
    assert trailing.window == 24
    assert training_start(trailing, 40) == 16
    assert training_start(trailing, 20) == 0
    assert with_scheme(trailing, "expanding").window is None


def test_a_series_that_shifted_level_prefers_the_recent_window() -> None:
    rng = np.random.default_rng(7)
    y = np.concatenate([np.full(12, 40.0), np.full(24, 100.0)]) + rng.normal(0, 1, 36)

    assert _trailing_wins(y, window=24, first_cut=24), "the old level drags the whole history down"


def test_a_series_whose_trend_bent_prefers_the_recent_window() -> None:
    slope = np.concatenate([np.full(18, 0.0), np.full(18, 4.0)])
    y = 100.0 + np.cumsum(slope)

    assert _trailing_wins(y, window=24, first_cut=24)


def test_a_stable_series_keeps_learning_from_all_of_it() -> None:
    rng = np.random.default_rng(11)
    y = 100.0 + rng.normal(0, 10, 120)

    assert not _trailing_wins(y, window=8, first_cut=60), "more history averages the noise away"


def test_a_run_records_the_window_it_learned_from() -> None:
    rng = np.random.default_rng(3)
    calendar = _calendar(120, DAILY)
    values = [
        100.0 + 10.0 * np.sin(index / 7 * 2 * np.pi) + rng.normal(0, 2) for index in range(120)
    ]
    plan = plan_backtest(len(values), 14, DAILY)
    assert plan.scheme == "rolling", "a long daily history is validated on trailing windows"

    output = run_forecast(
        ForecastInput(series=SeriesInput(calendar, values), frequency=DAILY, horizon=14)
    )
    window = output.diagnostics["training_window"]

    assert window["scheme"] == output.diagnostics["backtest_scheme"]
    assert window["cutoff"] == calendar[-1].isoformat()
    expected = plan.window if window["scheme"] == "rolling" else len(values)
    assert window["observations"] == expected
    assert window["start"] == calendar[len(values) - expected].isoformat()
    assert output.diagnostics["final_configuration"]["model"] == output.selected_model.value
    assert output.diagnostics["validated_horizon"] == plan.horizon
    assert "It learns from" in output.selection_rationale

    if output.selected_model is not ModelKind.ENSEMBLE:
        assert sorted(window["policies_compared"]) == ["expanding", "rolling"]


@pytest.mark.parametrize("scheme", ["expanding", "rolling"])
def test_the_fitted_line_lines_up_with_the_window_it_was_fitted_on(scheme: str) -> None:
    from app.forecasting.diagnostics import profile_series
    from app.forecasting.engine import _in_sample_fit

    values = np.arange(20, dtype=float)

    class _Echo(_Average):
        def fitted_values(self) -> list[float]:
            return list(self._seen)

        def fit(self, y, periods=None):  # type: ignore[no-untyped-def]
            self._seen = np.asarray(y, dtype=float)
            return self

    start = 0 if scheme == "expanding" else 12
    model = _Echo().fit(values[start:])
    fitted = _in_sample_fit(values, model, ModelKind.THETA, profile_series(values, MONTHLY), start)

    assert fitted[:start] == [None] * start
    assert fitted[start:] == pytest.approx(list(values[start:]))
