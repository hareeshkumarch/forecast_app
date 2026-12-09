from __future__ import annotations

import time
import uuid
from datetime import date
from types import SimpleNamespace

import numpy as np
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.database.sample_data import generate_csv_bytes
from app.forecasting.backtest import FitBudget, plan_backtest, run_backtest
from app.forecasting.engine import ForecastInput, SeriesInput, run_forecast
from app.forecasting.frequency import add_periods
from app.forecasting.models import HoltWintersForecaster, converged
from app.models.entities import ModelCandidate
from app.models.enums import ForecastFrequency, ModelKind, RunStatus
from app.services import dataset_service, forecast_service

MONTHLY = ForecastFrequency.MONTHLY
BASELINES = {"naive", "seasonal_naive"}


def _series(n: int = 60) -> tuple[list[date], np.ndarray]:
    t = np.arange(n)
    values = 200.0 + 2.0 * t + 30.0 * np.sin(2 * np.pi * t / 12)
    return [add_periods(date(2019, 1, 1), i, MONTHLY) for i in range(n)], values


class _Slow:
    def __init__(self, pause: float, converges: bool | None = None) -> None:
        self.pause = pause
        self.converges = converges
        self._last = 0.0
        self._fitted = (
            None if converges is None else SimpleNamespace(mle_retvals={"converged": converges})
        )

    @property
    def kind(self) -> ModelKind:
        return ModelKind.THETA

    @property
    def params(self) -> dict[str, object]:
        return {}

    @property
    def min_observations(self) -> int:
        return 2

    def fit(self, y: np.ndarray, periods: list[date]) -> None:
        time.sleep(self.pause)
        self._last = float(y[-1])

    def predict(self, horizon: int, future_periods: list[date]) -> np.ndarray:
        return np.full(horizon, self._last)


def _backtest(model: _Slow, budget: FitBudget | None, folds: int = 6):
    periods, values = _series()
    plan = plan_backtest(values.size, 3, MONTHLY, max_folds=folds)
    return run_backtest(
        lambda _y, _p: model, ModelKind.THETA, values, periods, plan, MONTHLY, budget=budget
    )


def test_a_model_that_would_overrun_its_allowance_stops_between_folds() -> None:
    result = _backtest(_Slow(0.05), FitBudget.starting_now(0.12, 60.0))

    assert result.stopped_by_budget
    assert result.failed, "a stopped model does not compete on a partial record"
    assert result.folds_planned == 6
    assert 0 < result.n_folds < 6
    assert result.fit_seconds <= 0.12 + 0.05, "it stops before the fold that would overrun"
    assert "budget" in (result.failure_reason or "")
    assert result.budget_seconds == pytest.approx(0.12, abs=0.01)


def test_a_model_is_not_started_once_the_run_has_spent_its_budget() -> None:
    result = _backtest(_Slow(0.0), FitBudget(candidate_seconds=30.0, run_deadline=0.0))

    assert result.stopped_by_budget and result.failed
    assert result.n_folds == 0
    assert "Not tried" in (result.failure_reason or "")


def test_a_model_inside_its_allowance_is_untouched() -> None:
    result = _backtest(_Slow(0.0), FitBudget.starting_now(30.0, 60.0))

    assert not result.stopped_by_budget
    assert not result.failed
    assert result.n_folds == result.folds_planned == 6


def test_folds_whose_optimiser_did_not_converge_are_counted() -> None:
    assert _backtest(_Slow(0.0, converges=False), None).folds_unconverged == 6
    assert _backtest(_Slow(0.0, converges=True), None).folds_unconverged == 0
    assert _backtest(_Slow(0.0), None).folds_unconverged == 0


def test_a_statsmodels_fit_reports_whether_it_converged() -> None:
    periods, values = _series()
    model = HoltWintersForecaster(MONTHLY)
    model.fit(values, periods)

    assert converged(model) in {True, False}
    assert converged(_Slow(0.0)) is None


def _forecast(**options: object):
    periods, values = _series()
    return run_forecast(
        ForecastInput(
            series=SeriesInput(periods=periods, values=[float(v) for v in values]),
            frequency=MONTHLY,
            horizon=3,
            max_folds=3,
            model_options=options or None,
        )
    )


def test_an_overrunning_run_still_forecasts_from_a_baseline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "forecast_candidate_budget_seconds", 1e-9)

    output = _forecast()
    rows = {row["model"]: row for row in output.candidates}
    chosen = rows[output.selected_model.value]

    assert set(chosen["params"].get("members", [chosen["model"]])) <= BASELINES
    assert not rows["naive"]["stopped_by_budget"], "baselines are never stopped"
    assert rows["naive"]["budget_seconds"] is None
    assert rows["holt_winters"]["stopped_by_budget"]
    report = output.diagnostics["fit_budget"]
    assert "holt_winters" in report["stopped"]
    assert report["candidate_seconds"] == 1e-9


def test_when_every_allowed_model_overruns_the_run_falls_back_and_says_why(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "forecast_candidate_budget_seconds", 1e-9)

    output = _forecast(candidate_models=["holt_winters", "theta"])

    assert output.used_fallback
    assert output.selected_model in {ModelKind.NAIVE, ModelKind.SEASONAL_NAIVE}
    assert "time budget" in output.selection_rationale


def test_every_candidate_reports_how_its_folds_went() -> None:
    output = _forecast()

    for row in output.candidates:
        if row["model"] in {"prophet", "ensemble"}:
            continue
        assert row["folds_planned"] == 3, row["model"]
        assert row["folds"] + row["folds_failed"] <= row["folds_planned"]
        assert row["folds_unconverged"] >= 0


async def test_a_stored_run_keeps_each_candidate_fit_report(session: AsyncSession) -> None:
    dataset, _profile = await dataset_service.create_from_upload(
        session, generate_csv_bytes(), "panel.csv", name="Panel"
    )
    await session.commit()
    run = await forecast_service.create_run(
        session, dataset_id=dataset.id, name="budgets", horizon=3, max_folds=2
    )
    run_id: uuid.UUID = run.id
    await session.commit()
    assert await forecast_service.execute_run(run_id) is RunStatus.COMPLETED
    session.expire_all()

    rows = {
        row.model: row
        for row in (
            await session.execute(select(ModelCandidate).where(ModelCandidate.run_id == run_id))
        ).scalars()
    }

    assert rows[ModelKind.NAIVE].budget_seconds is None
    assert rows[ModelKind.HOLT_WINTERS].budget_seconds is not None
    assert rows[ModelKind.HOLT_WINTERS].folds_planned == 2
    assert not rows[ModelKind.HOLT_WINTERS].stopped_by_budget
