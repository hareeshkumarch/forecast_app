from __future__ import annotations

import threading
import time
from datetime import date

import numpy as np
import pytest

from app.core.config import settings
from app.forecasting import engine as engine_module
from app.forecasting.backtest import FitBudget, plan_backtest, run_backtest
from app.forecasting.deadline import (
    FitDeadlineExceeded,
    fitting_until,
    optimiser_watch,
    out_of_time,
)
from app.forecasting.diagnostics import profile_series
from app.forecasting.engine import ForecastInput, SeriesInput, run_forecast
from app.forecasting.frequency import add_periods
from app.forecasting.models import (
    AutoEtsForecaster,
    GradientBoostingForecaster,
    HoltWintersForecaster,
    SarimaxForecaster,
)
from app.forecasting.tuning import SearchSpace, tune
from app.models.enums import ForecastFrequency, ModelKind

MONTHLY = ForecastFrequency.MONTHLY
FAR_AHEAD = 3_600.0


def _series(n: int = 72) -> tuple[list[date], np.ndarray]:
    rng = np.random.default_rng(11)
    t = np.arange(n)
    values = 200.0 + 2.0 * t + 30.0 * np.sin(2 * np.pi * t / 12) + rng.normal(0.0, 4.0, n)
    return [add_periods(date(2018, 1, 1), i, MONTHLY) for i in range(n)], values


def _already_passed() -> float:
    return time.monotonic() - 1.0


def _searching_models(values: np.ndarray) -> list:
    profile = profile_series(values, MONTHLY)
    return [
        HoltWintersForecaster(MONTHLY, profile),
        AutoEtsForecaster(MONTHLY, profile),
        SarimaxForecaster(MONTHLY, profile),
    ]


def test_no_deadline_is_set_unless_a_fit_is_given_one() -> None:
    assert not out_of_time()
    assert optimiser_watch() == {}


def test_a_deadline_ends_with_the_fit_it_was_set_for() -> None:
    with fitting_until(_already_passed()):
        assert out_of_time()
        with fitting_until(None):
            assert not out_of_time(), "a fit with no budget inside a budgeted one is not timed"
        assert out_of_time()
    assert not out_of_time()


def test_a_deadline_is_seen_only_by_the_thread_that_is_fitting_under_it() -> None:
    seen_elsewhere: list[bool] = []

    with fitting_until(_already_passed()):
        other = threading.Thread(target=lambda: seen_elsewhere.append(out_of_time()))
        other.start()
        other.join()
        assert out_of_time()

    assert seen_elsewhere == [False]


def test_an_optimiser_is_only_interrupted_once_its_deadline_has_passed() -> None:
    with fitting_until(time.monotonic() + FAR_AHEAD):
        optimiser_watch()["callback"](None)

    with fitting_until(_already_passed()), pytest.raises(FitDeadlineExceeded):
        optimiser_watch()["callback"](None)


def test_a_deadline_that_only_ends_the_search_never_interrupts_an_optimiser() -> None:
    with fitting_until(_already_passed(), interrupts=False):
        assert out_of_time()
        assert optimiser_watch() == {}


def test_a_search_past_its_deadline_keeps_the_first_alternative_that_fitted() -> None:
    periods, values = _series()

    for model in _searching_models(values):
        with fitting_until(_already_passed(), interrupts=False):
            model.fit(values, periods)

        assert model.params["search_cut_short"] is True, model.kind
        assert np.all(np.isfinite(model.predict(6, [])))

    sarimax = _searching_models(values)[2]
    with fitting_until(_already_passed(), interrupts=False):
        sarimax.fit(values, periods)
    assert tuple(sarimax.params["order"]) == sarimax._search_space(values)[0]  # type: ignore[arg-type]


@pytest.mark.parametrize("kind", [ModelKind.ETS, ModelKind.SARIMAX])
def test_an_optimisation_still_running_at_its_deadline_is_stopped(kind: ModelKind) -> None:
    periods, values = _series()
    model = next(model for model in _searching_models(values) if model.kind is kind)

    started = time.perf_counter()
    with fitting_until(_already_passed()), pytest.raises(FitDeadlineExceeded):
        model.fit(values, periods)

    assert time.perf_counter() - started < 5.0, "it stops at the next optimiser step"


def test_a_deadline_that_has_not_passed_changes_nothing_about_a_fit() -> None:
    periods, values = _series()

    for untimed, timed in zip(_searching_models(values), _searching_models(values), strict=True):
        untimed.fit(values, periods)
        with fitting_until(time.monotonic() + FAR_AHEAD):
            timed.fit(values, periods)

        assert timed.params == untimed.params, untimed.kind
        assert "search_cut_short" not in untimed.params
        assert np.array_equal(timed.predict(6, []), untimed.predict(6, []))


def _tuning_problem(n_rows: int = 240) -> tuple[np.ndarray, np.ndarray, SearchSpace]:
    rng = np.random.default_rng(4)
    matrix = rng.normal(0, 1, (n_rows, 3))
    target = matrix @ np.array([2.0, -1.0, 0.5]) + rng.normal(0, 0.1, n_rows)
    space = SearchSpace({"scale": [0.05, 0.2, 0.5, 0.8, 1.0, 1.3, 2.0, 5.0, 10.0, 20.0]})
    return matrix, target, space


def _scaled_fit(matrix: np.ndarray, target: np.ndarray, calls: list[object]):
    def fit_predict(params: dict[str, object], start: int, end: int) -> np.ndarray:
        calls.append(params["scale"])
        coefficients = np.linalg.lstsq(matrix[:start], target[:start], rcond=None)[0]
        return matrix[start:end] @ coefficients * float(params["scale"])  # type: ignore[arg-type]

    return fit_predict


def test_a_tuning_search_past_its_deadline_keeps_the_best_setting_it_scored() -> None:
    matrix, target, space = _tuning_problem()
    calls: list[object] = []
    fit_predict = _scaled_fit(matrix, target, calls)

    with fitting_until(_already_passed()):
        hurried = tune("hurried", matrix, target, space, fit_predict, 6)

    assert hurried.cut_short and hurried.as_dict()["search_cut_short"] is True
    assert hurried.fits == len(calls) == 1, "one setting was scored, then the search stopped"
    assert hurried.params["scale"] == calls[0]
    assert np.isfinite(hurried.score)

    unhurried = tune("hurried", matrix, target, space, fit_predict, 6)

    assert not unhurried.cut_short, "a search that was cut short is never served from cache"
    assert "search_cut_short" not in unhurried.as_dict()
    assert unhurried.params["scale"] == 1.0
    assert unhurried.fits > 1


def test_a_tuning_search_inside_its_deadline_is_the_same_search() -> None:
    matrix, target, space = _tuning_problem()

    untimed = tune("untimed", matrix, target, space, _scaled_fit(matrix, target, []), 6)
    with fitting_until(time.monotonic() + FAR_AHEAD):
        timed = tune("timed", matrix, target, space, _scaled_fit(matrix, target, []), 6)

    assert timed == untimed


def test_gradient_boosting_past_its_deadline_fits_the_setting_it_has() -> None:
    periods, values = _series(96)
    model = GradientBoostingForecaster(MONTHLY, profile_series(values, MONTHLY))

    with fitting_until(_already_passed()):
        model.fit(values, periods)
    future = [add_periods(periods[-1], step, MONTHLY) for step in range(1, 4)]

    assert model.params["search_cut_short"] is True
    assert model.params["tuning_fits"] == 1
    assert np.all(np.isfinite(model.predict(3, future)))


class _StopsItself:
    kind = ModelKind.THETA
    min_observations = 2

    def __init__(self, stuck_from: int | None = None) -> None:
        self.stuck_from = stuck_from
        self.params: dict[str, object] = {}
        self._last = 0.0

    def fit(self, y: np.ndarray, periods: list[date]) -> None:
        if self.stuck_from is not None and y.size >= self.stuck_from:
            raise FitDeadlineExceeded("still optimising")
        watch = optimiser_watch().get("callback")
        while self.stuck_from is None and watch is not None:
            time.sleep(0.005)
            watch(None)
        self._last = float(y[-1])

    def predict(self, horizon: int, future_periods: list[date]) -> np.ndarray:
        return np.full(horizon, self._last)


def _backtest(model: _StopsItself, budget: FitBudget | None, folds: int = 6):
    periods, values = _series(60)
    plan = plan_backtest(values.size, 3, MONTHLY, max_folds=folds)
    result = run_backtest(
        lambda _y, _p: model, ModelKind.THETA, values, periods, plan, MONTHLY, budget=budget
    )
    return result, plan


def test_a_fit_that_would_run_past_its_deadline_is_stopped_inside_its_first_fold() -> None:
    started = time.perf_counter()
    result, _plan = _backtest(_StopsItself(), FitBudget.starting_now(0.2, 60.0))
    elapsed = time.perf_counter() - started

    assert result.stopped_by_budget and result.failed
    assert result.n_folds == 0
    assert 0.2 <= elapsed < 2.0, "the fit ended at its deadline instead of running on"
    assert "fold 1 was still fitting" in (result.failure_reason or "")
    assert "0 of 6 folds" in (result.failure_reason or "")


def test_a_model_stopped_with_most_of_its_folds_run_competes_on_those_folds() -> None:
    periods, values = _series(60)
    plan = plan_backtest(values.size, 3, MONTHLY, max_folds=6)
    stuck_from = plan.cut_points[4]

    result, _plan = _backtest(_StopsItself(stuck_from), FitBudget.starting_now(60.0, 60.0))

    assert result.stopped_by_budget
    assert not result.failed, "four of six folds is enough to compare on"
    assert result.n_folds == 4 and result.windows == {0, 1, 2, 3}
    assert np.isfinite(result.wmape)
    assert "fold 5 was still fitting" in (result.failure_reason or "")


def test_a_model_stopped_with_too_few_folds_run_is_left_out() -> None:
    periods, values = _series(60)
    plan = plan_backtest(values.size, 3, MONTHLY, max_folds=6)

    result, _plan = _backtest(_StopsItself(plan.cut_points[2]), FitBudget.starting_now(60.0, 60.0))

    assert result.stopped_by_budget and result.failed
    assert result.n_folds == 2


def test_a_backtest_with_no_budget_sets_no_deadline() -> None:
    seen: list[bool] = []

    class _Watching(_StopsItself):
        def fit(self, y: np.ndarray, periods: list[date]) -> None:
            seen.append(bool(optimiser_watch()))
            self._last = float(y[-1])

    result, plan = _backtest(_Watching(), None)

    assert seen == [False] * plan.n_folds
    assert not result.failed and not result.stopped_by_budget


def test_the_final_fit_stops_searching_at_its_allowance_but_still_serves_the_winner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = engine_module.fitting_until
    final_fits: list[tuple[float | None, bool]] = []

    def expired_for_the_final_fit(at: float | None, *, interrupts: bool = True):
        final_fits.append((at, interrupts))
        return real(None if at is None else _already_passed(), interrupts=interrupts)

    monkeypatch.setattr(engine_module, "fitting_until", expired_for_the_final_fit)
    periods, values = _series()
    output = run_forecast(
        ForecastInput(
            series=SeriesInput(periods=periods, values=[float(v) for v in values]),
            frequency=MONTHLY,
            horizon=3,
            max_folds=2,
            model_options={"candidate_models": ["sarimax"]},
        )
    )
    served = output.diagnostics["final_configuration"]

    assert output.selected_model is ModelKind.SARIMAX and not output.used_fallback
    assert served["params"]["search_cut_short"] is True
    assert len(final_fits) == 1 and final_fits[0][1] is False
    allowance = settings.forecast_candidate_budget_seconds
    assert final_fits[0][0] == pytest.approx(time.monotonic() + allowance, abs=30.0)


def test_a_baseline_final_fit_is_not_timed(monkeypatch: pytest.MonkeyPatch) -> None:
    real = engine_module.fitting_until
    final_fits: list[float | None] = []

    def recording(at: float | None, *, interrupts: bool = True):
        final_fits.append(at)
        return real(at, interrupts=interrupts)

    monkeypatch.setattr(engine_module, "fitting_until", recording)
    periods, values = _series()
    run_forecast(
        ForecastInput(
            series=SeriesInput(periods=periods, values=[float(v) for v in values]),
            frequency=MONTHLY,
            horizon=3,
            max_folds=2,
            model_options={"candidate_models": ["naive"]},
        )
    )

    assert final_fits == [None]


def test_the_run_reports_how_its_budgets_are_enforced() -> None:
    periods, values = _series()
    output = run_forecast(
        ForecastInput(
            series=SeriesInput(periods=periods, values=[float(v) for v in values]),
            frequency=MONTHLY,
            horizon=3,
            max_folds=2,
            model_options={"candidate_models": ["theta", "naive"]},
        )
    )
    report = output.diagnostics["fit_budget"]

    assert report["enforcement"] == "cooperative"
    assert "optimiser step" in report["checked"]
