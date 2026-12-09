from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest

from app.forecasting.backtest import BacktestPlan, BacktestResult, FoldResult
from app.forecasting.calibration import COVERAGE_TOLERANCE_PP, MIN_COVERAGE_SAMPLE
from app.forecasting.engine import ForecastInput, SeriesInput, _interval_check, run_forecast
from app.forecasting.scenarios import build_intervals
from app.models.enums import ForecastFrequency, ModelKind
from app.services import accuracy_service

WEEKLY = ForecastFrequency.WEEKLY
WEEKS = 156
HORIZON = 8


def weeks(count: int = WEEKS, start: date = date(2023, 1, 2)) -> list[date]:
    return [start + timedelta(weeks=index) for index in range(count)]


def seasonal(count: int = WEEKS, noise: float = 20.0, seed: int = 41) -> list[float]:
    rng = np.random.default_rng(seed)
    index = np.arange(count)
    level = 900.0 + 2.0 * index
    season = 120.0 * np.sin(index * 2.0 * np.pi / 52.0)
    return list(level + season + rng.normal(0.0, noise, size=count))


DAYS = 200
DAILY = ForecastFrequency.DAILY


def days(count: int = DAYS, start: date = date(2023, 1, 2)) -> list[date]:
    return [start + timedelta(days=index) for index in range(count)]


def weekly_shape(count: int = DAYS, noise: float = 12.0, seed: int = 19) -> list[float]:
    rng = np.random.default_rng(seed)
    index = np.arange(count)
    level = 400.0 + 0.8 * index
    season = 70.0 * np.sin(index * 2.0 * np.pi / 7.0)
    return list(level + season + rng.normal(0.0, noise, size=count))


def _check(
    periods: list[date], values: list[float], frequency: ForecastFrequency
) -> dict[str, object]:
    output = run_forecast(
        ForecastInput(
            series=SeriesInput(periods=periods, values=values),
            frequency=frequency,
            horizon=HORIZON,
            confidence_level=0.8,
        )
    )
    result = output.diagnostics["interval_check"]
    assert isinstance(result, dict)
    return result


@pytest.fixture(scope="module")
def check() -> dict[str, object]:
    return _check(days(), weekly_shape(), DAILY)


class TestEveryRunChecksTheRangeItIsAboutToPublish:
    def test_the_check_runs_and_says_what_it_measured_against(
        self, check: dict[str, object]
    ) -> None:
        assert check["measured"] is True
        assert check["nominal"] == 0.8
        assert check["served"], "the served band was measured on held-out folds"

    def test_it_reports_a_share_per_horizon_within_the_published_reach(
        self, check: dict[str, object]
    ) -> None:
        served = check["served"]
        assert isinstance(served, list)
        horizons = [row["horizon"] for row in served]

        assert horizons == sorted(horizons)
        assert max(horizons) <= HORIZON
        assert all(0.0 <= row["observed"] <= 1.0 for row in served)
        assert all(row["nominal"] == 0.8 for row in served)

    def test_a_verdict_is_reached_rather_than_left_implicit(self, check: dict[str, object]) -> None:
        assert isinstance(check["served_holds"], bool)
        gap = check["served_worst_gap_pp"]
        assert gap is None or isinstance(gap, float)
        if isinstance(gap, float) and check["served_holds"]:
            assert abs(gap) <= COVERAGE_TOLERANCE_PP

    def test_the_repair_is_offered_beside_the_measurement_not_applied_silently(
        self, check: dict[str, object]
    ) -> None:
        halfwidths = check["conformal_halfwidths"]
        assert isinstance(halfwidths, dict)
        assert halfwidths, "a conformal width is computed for at least one horizon"
        assert all(width > 0 for width in halfwidths.values())

        widths = [halfwidths[key] for key in sorted(halfwidths, key=int)]
        assert widths == sorted(widths), "conformal widths never narrow with the horizon"

    def test_the_candidate_band_is_judged_only_on_windows_it_did_not_see(
        self, check: dict[str, object]
    ) -> None:
        assert check["method"] == "calibrated_on_earlier_folds_only"
        assert isinstance(check["candidate"], list)
        assert (
            0 < check["candidate_pooled_observations"] < check["served_pooled_observations"]
        ), "the earliest window has nothing before it to calibrate on"
        assert check["verdict"] in {
            "served_holds",
            "candidate_holds",
            "neither_holds",
            "insufficient_evidence",
        }

    def test_each_share_comes_with_its_sample_size_and_width(
        self, check: dict[str, object]
    ) -> None:
        served = check["served"]
        assert isinstance(served, list)

        for row in served:
            assert row["measurable"] == (row["n_observations"] >= MIN_COVERAGE_SAMPLE)
            assert row["mean_width"] is not None and row["mean_width"] > 0
        assert check["served_pooled_width"] is not None
        assert check["demand_class"]

    def test_the_pooled_figure_says_how_much_evidence_is_behind_it(
        self, check: dict[str, object]
    ) -> None:
        seen = check["served_pooled_observations"]

        assert isinstance(seen, int) and seen >= MIN_COVERAGE_SAMPLE
        assert check["served_pooled"] is not None
        assert 0.0 <= float(check["served_pooled"]) <= 1.0  # type: ignore[arg-type]
        assert isinstance(check["served_pooled_holds"], bool)


class TestTheCheckDoesNotInventAnAnswer:
    def test_a_series_too_short_to_backtest_says_it_could_not_measure(self) -> None:
        output = run_forecast(
            ForecastInput(
                series=SeriesInput(periods=weeks(6), values=[10.0, 12.0, 11.0, 13.0, 12.0, 14.0]),
                frequency=WEEKLY,
                horizon=2,
            )
        )
        check = output.diagnostics["interval_check"]

        assert isinstance(check, dict)
        if not check["measured"]:
            assert check["reason"]

    def test_a_band_floored_at_zero_is_checked_as_it_would_be_served(self) -> None:
        rng = np.random.default_rng(7)
        spiky = [float(max(0.0, rng.normal(4.0, 14.0))) for _ in range(WEEKS)]

        output = run_forecast(
            ForecastInput(
                series=SeriesInput(periods=weeks(), values=spiky),
                frequency=WEEKLY,
                horizon=HORIZON,
                confidence_level=0.8,
            )
        )
        check = output.diagnostics["interval_check"]

        assert isinstance(check, dict)
        assert check["measured"] is True
        assert 0.0 <= float(check["served_pooled"]) <= 1.0  # type: ignore[arg-type]


def _drifting_errors(folds: int = 16) -> tuple[BacktestResult, BacktestPlan, np.ndarray]:
    values = np.full(60, 100.0)
    plan = BacktestPlan(
        scheme="expanding", horizon=1, cut_points=list(range(40, 40 + folds)), initial_train=40
    )
    result = BacktestResult(model=ModelKind.NAIVE)
    result.folds = [
        FoldResult(
            fold=index,
            train_size=40 + index,
            test_size=1,
            y_true=[100.0 + (1 if index % 2 else -1) * 4.0 * (index + 1)],
            y_pred=[100.0],
            y_step=[1],
        )
        for index in range(folds)
    ]
    return result, plan, values


class TestTheBandIsNeverGradedOnWhatItWasBuiltFrom:
    def test_errors_that_keep_growing_are_caught_rather_than_absorbed(self) -> None:
        result, plan, values = _drifting_errors()
        everything = build_intervals(np.array([100.0]), result, 0.8, history=values)
        inside_its_own = sum(
            everything.lower[0] <= fold.y_true[0] <= everything.upper[0] for fold in result.folds
        ) / len(result.folds)

        check = _interval_check(result, plan, values, 0.8, False, "smooth")

        assert inside_its_own >= 0.8, "a band built from every error covers those same errors"
        assert check["sufficient_evidence"] is True
        assert check["served_pooled_holds"] is False
        assert float(check["served_pooled"]) < 0.8 - COVERAGE_TOLERANCE_PP / 100  # type: ignore[arg-type]

    def test_a_later_surprise_does_not_widen_the_band_for_the_windows_before_it(self) -> None:
        result, plan, values = _drifting_errors(10)
        before = _interval_check(result, plan, values, 0.8, False, "smooth")

        result.folds[-1].y_true[0] = 10_000.0
        after = _interval_check(result, plan, values, 0.8, False, "smooth")

        assert after["served_pooled_observations"] == before["served_pooled_observations"]
        assert float(after["served_pooled"]) <= float(before["served_pooled"])  # type: ignore[arg-type]

    def test_too_little_held_out_evidence_says_so(self) -> None:
        result, plan, values = _drifting_errors(4)

        check = _interval_check(result, plan, values, 0.8, False, "smooth")

        assert check["sufficient_evidence"] is False
        assert check["verdict"] == "insufficient_evidence"
        assert check["served_pooled_holds"] is False

        caveats = accuracy_service._backtest_interval_caveats({"interval_check": check}, 0.8)
        assert caveats and "too few to vouch for it" in caveats[0]

    def test_a_candidate_that_held_where_the_served_band_did_not_is_named(self) -> None:
        caveats = accuracy_service._backtest_interval_caveats(
            {
                "interval_check": {
                    "measured": True,
                    "sufficient_evidence": True,
                    "served_pooled_holds": False,
                    "served_pooled_gap_pp": -30.0,
                    "served_pooled_observations": 24,
                    "verdict": "candidate_holds",
                }
            },
            0.8,
        )

        assert len(caveats) == 1
        assert "30 points narrower" in caveats[0]
        assert "published range is the one to distrust" in caveats[0]
