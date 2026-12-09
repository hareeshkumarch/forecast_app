from __future__ import annotations

import numpy as np
import pytest

from app.forecasting.backtest import (
    BacktestPlan,
    BacktestResult,
    FoldResult,
    run_backtest,
    score_folds,
)
from app.forecasting.models import Forecaster
from app.forecasting.selection import compare_on_common_windows, select_model
from app.models.enums import ForecastFrequency, ModelKind

MONTHLY = ForecastFrequency.MONTHLY
TRUTH = 100.0
STEPS = 2
BY_ERROR = {"mae": 1.0}


def _scored(model: ModelKind, misses: dict[int, float], *, failed: int = 0) -> BacktestResult:
    result = BacktestResult(model=model, mase_scale=10.0, folds_failed=failed)
    result.folds = [
        FoldResult(
            fold=window,
            train_size=20,
            test_size=STEPS,
            y_true=[TRUTH] * STEPS,
            y_pred=[TRUTH + miss] * STEPS,
            y_step=list(range(1, STEPS + 1)),
        )
        for window, miss in misses.items()
    ]
    score_folds(result)
    return result


def test_a_candidate_that_skipped_the_hard_windows_cannot_win_on_the_easy_ones() -> None:
    robust = _scored(ModelKind.SEASONAL_NAIVE, {0: 2.0, 1: 2.0, 2: 20.0, 3: 20.0})
    fragile = _scored(ModelKind.THETA, {0: 3.0, 1: 3.0}, failed=2)
    assert fragile.mae < robust.mae, "on its own windows the fragile model looks better"

    selection = select_model([robust, fragile], metric_weights=BY_ERROR)

    assert selection.winner is not None
    assert selection.winner.result.model is ModelKind.SEASONAL_NAIVE
    assert robust.windows == fragile.windows == {0, 1}
    assert robust.mae == pytest.approx(2.0)
    assert robust.mase == pytest.approx(0.2)
    assert (selection.windows.compared, selection.windows.evaluable) == (2, 4)
    assert "same 2 of 4" in selection.rationale


def test_every_contender_is_scored_on_the_same_dates_and_lead_times() -> None:
    results = [
        _scored(ModelKind.NAIVE, {0: 1.0, 1: 1.0, 2: 1.0, 3: 1.0}),
        _scored(ModelKind.ETS, {1: 4.0, 2: 4.0, 3: 4.0}),
        _scored(ModelKind.THETA, {0: 2.0, 1: 2.0, 2: 2.0, 3: 2.0}),
    ]

    windows = compare_on_common_windows(results)

    assert (windows.compared, windows.evaluable) == (3, 4)
    assert all(result.windows == {1, 2, 3} for result in results)
    assert {tuple(fold.steps()) for result in results for fold in result.folds} == {(1, 2)}


def test_a_candidate_that_forecast_too_few_windows_is_set_aside_with_its_reason() -> None:
    robust = _scored(ModelKind.SEASONAL_NAIVE, {0: 5.0, 1: 5.0, 2: 5.0, 3: 5.0})
    fragile = _scored(ModelKind.SARIMAX, {3: 0.0}, failed=3)
    fragile.failure_reason = "RuntimeError: failed to converge"

    selection = select_model([robust, fragile], metric_weights=BY_ERROR)

    assert selection.winner is not None
    assert selection.winner.result.model is ModelKind.SEASONAL_NAIVE
    assert fragile.failed
    assert fragile.failure_reason is not None
    assert "1 of the 4 validation windows" in fragile.failure_reason
    assert "failed to converge" in fragile.failure_reason
    assert robust.n_folds == 4, "the set-aside model does not shrink anyone else's evidence"
    assert selection.windows.compared == selection.windows.evaluable == 4


def test_a_window_no_candidate_could_forecast_does_not_narrow_the_comparison() -> None:
    results = [
        _scored(ModelKind.NAIVE, {1: 1.0, 2: 1.0}),
        _scored(ModelKind.THETA, {1: 2.0, 2: 2.0}),
    ]

    selection = select_model(results, metric_weights=BY_ERROR)

    assert selection.windows.compared == selection.windows.evaluable == 2
    assert "same" not in selection.rationale


class _Steady(Forecaster):
    kind = ModelKind.NAIVE
    min_observations = 1

    def __init__(self, lift: float = 0.0, breaks_after: int | None = None) -> None:
        self._lift = lift
        self._breaks_after = breaks_after
        self._last = 0.0

    def fit(self, y, periods=None):  # type: ignore[no-untyped-def]
        if self._breaks_after is not None and np.asarray(y).size > self._breaks_after:
            raise RuntimeError("failed to converge")
        self._last = float(y[-1])
        return self

    def predict(self, horizon, periods=None):  # type: ignore[no-untyped-def]
        return np.full(horizon, self._last * (1.0 + self._lift))

    @property
    def params(self) -> dict[str, object]:
        return {}


def test_a_backtested_model_that_breaks_on_the_late_windows_loses_to_one_that_held() -> None:
    from datetime import date

    from app.forecasting.frequency import add_periods

    y = np.concatenate([np.full(20, 100.0), np.full(8, 160.0)])
    calendar = [add_periods(date(2022, 1, 1), index, MONTHLY) for index in range(y.size)]
    plan = BacktestPlan(
        scheme="expanding", horizon=2, cut_points=[12, 16, 20, 24], initial_train=12
    )

    held = run_backtest(lambda _y, _p: _Steady(), ModelKind.NAIVE, y, calendar, plan, MONTHLY)
    broke = run_backtest(
        lambda _y, _p: _Steady(lift=0.02, breaks_after=16),
        ModelKind.THETA,
        y,
        calendar,
        plan,
        MONTHLY,
    )
    assert broke.folds_failed == 2
    assert broke.mae < held.mae, "the level shift only hits the windows it never reached"

    selection = select_model([held, broke], metric_weights=BY_ERROR)

    assert selection.winner is not None
    assert selection.winner.result.model is ModelKind.NAIVE
