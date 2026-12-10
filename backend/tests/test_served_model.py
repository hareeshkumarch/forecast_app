from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from app.forecasting import engine as engine_module
from app.forecasting.backtest import BacktestResult, FoldResult, plan_backtest, run_backtest
from app.forecasting.engine import ForecastInput, InsufficientDataError, SeriesInput, run_forecast
from app.forecasting.frequency import add_periods
from app.forecasting.metrics import accuracy_from_wmape
from app.forecasting.models import NaiveForecaster, SeasonalNaiveForecaster
from app.forecasting.scenarios import build_intervals
from app.models.enums import ForecastFrequency, ModelKind

MONTHLY = ForecastFrequency.MONTHLY
HISTORY = 48
HORIZON = 3


def _seasonal() -> tuple[list[date], list[float]]:
    pattern = [80.0, 95.0, 120.0, 150.0, 170.0, 160.0, 140.0, 125.0, 110.0, 100.0, 90.0, 85.0]
    values = [pattern[index % 12] for index in range(HISTORY)]
    return [add_periods(date(2020, 1, 1), index, MONTHLY) for index in range(HISTORY)], values


def _forecast(models: list[str]):
    periods, values = _seasonal()
    return run_forecast(
        ForecastInput(
            series=SeriesInput(periods=periods, values=values),
            frequency=MONTHLY,
            horizon=HORIZON,
            max_folds=3,
            model_options={"candidate_models": models},
        )
    )


def _break_the_final_forecast(monkeypatch, cls, how: str) -> None:
    real_fit, real_predict = cls.fit, cls.predict

    def fit(self, y, periods):
        self._final = y.size == HISTORY
        if self._final and how == "fit raises":
            raise RuntimeError("refit exploded")
        real_fit(self, y, periods)

    def predict(self, horizon, future_periods):
        predicted = real_predict(self, horizon, future_periods)
        if not getattr(self, "_final", False):
            return predicted
        if how == "predict raises":
            raise RuntimeError("prediction exploded")
        if how == "too short":
            return predicted[:-1]
        if how == "not finite":
            return np.where(np.arange(predicted.size) == 1, np.nan, predicted)
        return predicted

    monkeypatch.setattr(cls, "fit", fit)
    monkeypatch.setattr(cls, "predict", predict)


@pytest.mark.parametrize("how", ["fit raises", "predict raises", "too short", "not finite"])
def test_a_winner_that_cannot_forecast_is_replaced_and_everything_follows_the_replacement(
    monkeypatch, how
) -> None:
    clean = _forecast(["seasonal_naive", "naive"])
    assert clean.selected_model is ModelKind.SEASONAL_NAIVE

    _break_the_final_forecast(monkeypatch, SeasonalNaiveForecaster, how)
    calibrated: list[ModelKind] = []
    real_build = engine_module.build_intervals

    def recording(point, backtest, *args, **kwargs):
        calibrated.append(backtest.model)
        return real_build(point, backtest, *args, **kwargs)

    monkeypatch.setattr(engine_module, "build_intervals", recording)
    served = _forecast(["seasonal_naive", "naive"])
    rows = {row["model"]: row for row in served.candidates}

    assert served.used_fallback and served.selected_model is ModelKind.NAIVE
    assert len(served.point_forecast) == len(served.forecast_periods) == HORIZON
    assert np.all(np.isfinite(served.point_forecast))
    assert rows["naive"]["selected"] and not rows["seasonal_naive"]["selected"]
    assert served.metrics["wmape"] == pytest.approx(rows["naive"]["wmape"])
    assert served.metrics["accuracy"] == pytest.approx(accuracy_from_wmape(rows["naive"]["wmape"]))
    assert served.metrics["accuracy"] < clean.metrics["accuracy"]
    assert calibrated[0] is ModelKind.NAIVE, "the served bands come from the naive residuals"
    assert served.diagnostics["served_fallback"] == {
        "won_backtest": "seasonal_naive",
        "served": "naive",
        "measured": True,
    }
    assert "seasonal_naive won the backtest" in (served.fallback_reason or "")


def test_a_fallback_that_was_not_a_candidate_is_measured_before_it_is_served(monkeypatch) -> None:
    _break_the_final_forecast(monkeypatch, SeasonalNaiveForecaster, "fit raises")

    served = _forecast(["seasonal_naive"])
    rows = {row["model"]: row for row in served.candidates}

    assert served.selected_model is ModelKind.NAIVE
    assert rows["naive"]["selected"] and rows["naive"]["folds"] > 0
    assert served.metrics["wmape"] == pytest.approx(rows["naive"]["wmape"])
    assert served.diagnostics["served_fallback"]["measured"] is True


def test_when_even_the_naive_baseline_cannot_forecast_the_run_says_so(monkeypatch) -> None:
    _break_the_final_forecast(monkeypatch, NaiveForecaster, "too short")

    with pytest.raises(InsufficientDataError, match="naive baseline"):
        _forecast(["naive"])


def _declining(floor: float) -> tuple[list[date], list[float]]:
    values = list(np.linspace(60.0, 1.0, 60) + floor)
    return [add_periods(date(2021, 1, 1), index, MONTHLY) for index in range(60)], values


@pytest.mark.parametrize("floor", [0.0, -30.0])
def test_bands_always_hold_the_point_and_a_nonnegative_target_stays_nonnegative(floor) -> None:
    periods, values = _declining(floor)
    output = run_forecast(
        ForecastInput(
            series=SeriesInput(periods=periods, values=values),
            frequency=MONTHLY,
            horizon=5,
            max_folds=3,
            model_options={"candidate_models": ["naive"]},
        )
    )
    point = np.asarray(output.point_forecast)
    lower, upper = np.asarray(output.lower_bound), np.asarray(output.upper_bound)

    assert np.all(lower <= point) and np.all(point <= upper)
    assert np.all(np.asarray(output.worst_case) <= lower)
    assert np.all(upper <= np.asarray(output.best_case))
    if floor == 0.0:
        assert np.all(lower >= 0.0), "a strictly positive history never forecasts below zero"
    else:
        assert point.min() < 0.0, "a signed target keeps its negative forecasts"


def test_a_biased_band_is_widened_to_hold_its_own_point() -> None:
    over = BacktestResult(
        model=ModelKind.NAIVE,
        folds=[
            FoldResult(
                fold=index, train_size=10, test_size=1, y_true=[110.0 + index], y_pred=[100.0]
            )
            for index in range(12)
        ],
    )

    bands = build_intervals(np.array([100.0, 100.0]), over, 0.8)

    assert np.all(bands.lower <= 100.0) and np.all(bands.upper >= 100.0)


class _Plunging:
    kind = ModelKind.NAIVE
    min_observations = 1

    @property
    def params(self) -> dict[str, object]:
        return {}

    def fit(self, y: np.ndarray, periods: list[date]) -> None:
        self._last = float(y[-1])

    def predict(self, horizon: int, future_periods: list[date]) -> np.ndarray:
        return self._last - 40.0 * np.arange(1, horizon + 1)


@pytest.mark.parametrize("floor", [0.0, -30.0])
def test_a_backtest_scores_the_same_support_the_forecast_serves(floor) -> None:
    periods, values = _declining(floor)
    y = np.asarray(values)
    plan = plan_backtest(y.size, 3, MONTHLY, max_folds=3)

    result = run_backtest(lambda _y, _p: _Plunging(), ModelKind.NAIVE, y, periods, plan, MONTHLY)
    predicted = [value for fold in result.folds for value in fold.y_pred]

    assert predicted
    if floor == 0.0:
        assert min(predicted) == 0.0
    else:
        assert min(predicted) < 0.0


async def test_every_accuracy_view_says_how_far_ahead_it_was_measured(client, session) -> None:
    import uuid

    from app.core.errors import ValidationError
    from app.models.enums import RunStatus
    from app.services import dataset_service, forecast_service

    rows = ["month,units"] + [
        f"{add_periods(date(2023, 1, 1), index, MONTHLY).isoformat()},{100 + 5 * index + index % 3}"
        for index in range(12)
    ]
    dataset, _profile = await dataset_service.create_from_upload(
        session, "\n".join(rows).encode(), "units.csv", name="A year"
    )
    await session.commit()
    dataset_id = dataset.id

    with pytest.raises(ValidationError, match="at most 6"):
        await forecast_service.create_run(session, dataset_id=dataset_id, horizon=7)
    await session.rollback()

    run = await forecast_service.create_run(session, dataset_id=dataset_id, horizon=6)
    run_id: uuid.UUID = run.id
    await session.commit()
    assert await forecast_service.execute_run(run_id) is RunStatus.COMPLETED

    metrics = (await client.get(f"/api/forecasts/{run_id}/metrics")).json()
    accuracy = (await client.get(f"/api/forecasts/{run_id}/accuracy")).json()
    summary = (await client.get("/api/dashboard/summary", params={"run_id": str(run_id)})).json()
    card = next(card for card in summary["kpis"] if card["key"] == "forecast_accuracy")

    assert metrics["horizon"] == 6 and metrics["validated_horizon"] == 3
    assert "validate 3 step(s) ahead" in metrics["validation_scope"]
    assert "full 6" in metrics["validation_scope"]
    assert accuracy["backtest"]["validated_horizon"] == 3
    assert metrics["validation_scope"] in accuracy["caveats"]
    assert card["scope"] == "Backtested 3 of 6 steps ahead"


def test_the_run_confidence_is_the_one_control_that_moves_the_served_band() -> None:
    import uuid
    from types import SimpleNamespace

    from pydantic import ValidationError as RequestRejected

    from app.schemas.forecast import ForecastRunRequest
    from app.services.plan_service import request_of

    periods, values = _seasonal()
    noisy = [value + (index % 5) * 4.0 for index, value in enumerate(values)]

    def widths(confidence: float) -> np.ndarray:
        output = run_forecast(
            ForecastInput(
                series=SeriesInput(periods=periods, values=noisy),
                frequency=MONTHLY,
                horizon=HORIZON,
                max_folds=3,
                confidence_level=confidence,
                model_options={"candidate_models": ["seasonal_naive"]},
            )
        )
        return np.asarray(output.upper_bound) - np.asarray(output.lower_bound)

    narrow, wide = widths(0.55), widths(0.95)
    assert np.all(wide >= narrow) and np.any(wide > narrow)

    with pytest.raises(RequestRejected):
        ForecastRunRequest(dataset_id=uuid.uuid4(), prophet_interval_width=0.95)

    saved = SimpleNamespace(
        settings={"dataset_id": str(uuid.uuid4()), "horizon": 3, "prophet_interval_width": 0.9}
    )
    assert request_of(saved).horizon == 3, "a plan saved with the retired setting still runs"
