from __future__ import annotations

from datetime import date
from itertools import pairwise

import numpy as np
import pytest

from app.core.config import settings
from app.forecasting.models import GradientBoostingForecaster, gbm_minimum_rows
from app.forecasting.selection import INTERMITTENT_METRIC_WEIGHTS
from app.forecasting.tuning import (
    SearchSpace,
    _neighbours,
    _refine,
    blended_error,
    cache_key,
    evaluation_budget,
    search_width,
    tune,
    validation_splits,
)
from app.models.enums import ForecastFrequency


def _linear_problem(n_rows: int = 120) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(1)
    matrix = rng.normal(0, 1, (n_rows, 3))
    target = matrix @ np.array([2.0, -1.0, 0.5]) + rng.normal(0, 0.1, n_rows)
    return matrix, target


def _recorded_linear(matrix: np.ndarray, target: np.ndarray, calls: list[tuple]):
    def fit_predict(params: dict[str, object], start: int, end: int) -> np.ndarray:
        calls.append((tuple(sorted(params.items())), start, end))
        coefficients = np.linalg.lstsq(matrix[:start], target[:start], rcond=None)[0]
        scale = float(params["scale"])  # type: ignore[arg-type]
        return matrix[start:end] @ coefficients * scale + float(params.get("shift", 0.0))  # type: ignore[arg-type]

    return fit_predict


def test_budget_grows_with_history_but_stays_bounded() -> None:
    assert evaluation_budget(24, 100) >= 4
    assert evaluation_budget(10_000, 100) <= 24
    assert evaluation_budget(10_000, 6) == 6


def test_validation_splits_are_chronological_and_disjoint() -> None:
    splits = validation_splits(240, 6)

    assert len(splits) >= 2
    assert all(start < end for start, end in splits)
    for (_, first_end), (second_start, _) in pairwise(splits):
        assert first_end <= second_start


def test_short_history_skips_tuning_rather_than_overfitting() -> None:
    matrix, target = _linear_problem(8)
    space = SearchSpace({"scale": [0.5, 1.0, 2.0]})

    result = tune("linear", matrix, target, space, lambda *_: np.zeros(1), 6)

    assert result.method == "defaults_short_history"
    assert result.evaluations == 0


def test_tuning_picks_the_parameter_that_validates_best() -> None:
    matrix, target = _linear_problem()
    space = SearchSpace({"scale": [0.1, 1.0, 10.0]})

    def fit_predict(params: dict[str, object], start: int, end: int) -> np.ndarray:
        coefficients = np.linalg.lstsq(matrix[:start], target[:start], rcond=None)[0]
        return matrix[start:end] @ coefficients * float(params["scale"])  # type: ignore[arg-type]

    result = tune("scaled_linear", matrix, target, space, fit_predict, 6)

    assert result.params["scale"] == 1.0, "only the unscaled fit reproduces the target"
    assert result.evaluations >= 3, "every candidate in the grid was scored"
    assert result.folds >= 1
    assert np.isfinite(result.score)


def test_repeated_tuning_is_served_from_cache() -> None:
    matrix, target = _linear_problem()
    space = SearchSpace({"scale": [0.1, 1.0, 10.0]})
    calls = {"n": 0}

    def fit_predict(params: dict[str, object], start: int, end: int) -> np.ndarray:
        calls["n"] += 1
        coefficients = np.linalg.lstsq(matrix[:start], target[:start], rcond=None)[0]
        return matrix[start:end] @ coefficients * float(params["scale"])  # type: ignore[arg-type]

    first = tune("cached", matrix, target, space, fit_predict, 6)
    after_first = calls["n"]
    second = tune("cached", matrix, target, space, fit_predict, 6)

    assert calls["n"] == after_first, "a repeated search must not refit"
    assert second.params == first.params


def test_a_failing_candidate_does_not_sink_the_search() -> None:
    matrix, target = _linear_problem()
    space = SearchSpace({"mode": ["broken", "good"]})

    def fit_predict(params: dict[str, object], start: int, end: int) -> np.ndarray:
        if params["mode"] == "broken":
            raise RuntimeError("did not converge")
        coefficients = np.linalg.lstsq(matrix[:start], target[:start], rcond=None)[0]
        return matrix[start:end] @ coefficients

    result = tune("resilient", matrix, target, space, fit_predict, 6)
    assert result.params["mode"] == "good"
    assert result.evaluations == 2, "a setting that failed was still tried"


def test_a_search_where_nothing_fitted_says_so() -> None:
    matrix, target = _linear_problem()
    space = SearchSpace({"mode": ["broken", "also_broken"]})

    def always_fails(_params: dict[str, object], _start: int, _end: int) -> np.ndarray:
        raise RuntimeError("did not converge")

    result = tune("hopeless", matrix, target, space, always_fails, 6)

    assert result.evaluations == 2
    assert result.fits == 2
    assert result.method == "defaults_all_candidates_failed"
    assert not np.isfinite(result.score)


def test_two_feature_sets_over_the_same_target_are_different_searches() -> None:
    _matrix, target = _linear_problem()
    rng = np.random.default_rng(7)
    left = rng.normal(0, 1, (120, 3))
    right = rng.normal(0, 1, (120, 3))
    space = SearchSpace({"scale": [0.1, 1.0]})

    assert cache_key("gbm", left, target, space, 6) != cache_key("gbm", right, target, space, 6)


def test_two_search_spaces_with_the_same_keys_are_different_searches() -> None:
    matrix, target = _linear_problem()

    narrow = SearchSpace({"scale": [0.1, 1.0]})
    wide = SearchSpace({"scale": [0.1, 1.0, 10.0, 100.0]})

    assert cache_key("gbm", matrix, target, narrow, 6) != cache_key("gbm", matrix, target, wide, 6)


def test_the_horizon_is_part_of_the_search() -> None:
    matrix, target = _linear_problem()
    space = SearchSpace({"scale": [0.1, 1.0]})

    assert cache_key("gbm", matrix, target, space, 3) != cache_key("gbm", matrix, target, space, 12)


def test_the_same_search_is_the_same_key() -> None:
    matrix, target = _linear_problem()
    space = SearchSpace({"scale": [0.1, 1.0]})

    assert cache_key("gbm", matrix, target, space, 6) == cache_key(
        "gbm", matrix.copy(), target.copy(), SearchSpace({"scale": [0.1, 1.0]}), 6
    )


def test_the_search_scores_by_the_metrics_the_run_scores_by() -> None:
    actual = np.array([0.0, 0.0, 10.0, 0.0, 0.0, 8.0])
    all_zeros = np.zeros(6)
    honest = np.array([1.0, 1.0, 7.0, 1.0, 1.0, 6.0])

    unavailable = {"smape": 1.0}
    absolute = dict(INTERMITTENT_METRIC_WEIGHTS)

    assert blended_error(actual, honest, unavailable) < blended_error(
        actual, all_zeros, unavailable
    )
    assert blended_error(actual, honest, unavailable) == pytest.approx(
        blended_error(actual, honest, None)
    )
    assert blended_error(actual, honest, absolute) < blended_error(actual, all_zeros, absolute)


def test_no_weights_falls_back_to_the_plain_error() -> None:
    actual = np.array([10.0, 20.0, 30.0])
    predicted = np.array([11.0, 19.0, 31.0])

    assert blended_error(actual, predicted, None) == pytest.approx(
        blended_error(actual, predicted, {})
    )


def test_screening_on_one_fold_buys_a_wider_search() -> None:
    assert search_width(240, 100, 3) > evaluation_budget(240, 100)
    assert search_width(240, 100, 1) == evaluation_budget(240, 100)
    assert search_width(240, 5, 3) <= 5


def test_halving_still_finds_the_parameter_that_validates_best() -> None:
    matrix, target = _linear_problem(240)
    space = SearchSpace({"scale": [0.05, 0.2, 0.5, 0.8, 1.0, 1.3, 2.0, 5.0, 10.0, 20.0]})

    def fit_predict(params: dict[str, object], start: int, end: int) -> np.ndarray:
        coefficients = np.linalg.lstsq(matrix[:start], target[:start], rcond=None)[0]
        return matrix[start:end] @ coefficients * float(params["scale"])  # type: ignore[arg-type]

    result = tune("halved", matrix, target, space, fit_predict, 6)

    assert result.params["scale"] == 1.0
    assert "halving" in result.method
    assert result.evaluations == 10, "every setting was screened"
    assert result.fits < result.evaluations * result.folds, "screening spared full scoring"


def test_a_small_space_is_not_screened() -> None:
    matrix, target = _linear_problem(240)
    space = SearchSpace({"scale": [0.1, 1.0, 10.0]})

    def fit_predict(params: dict[str, object], start: int, end: int) -> np.ndarray:
        coefficients = np.linalg.lstsq(matrix[:start], target[:start], rcond=None)[0]
        return matrix[start:end] @ coefficients * float(params["scale"])  # type: ignore[arg-type]

    result = tune("unscreened", matrix, target, space, fit_predict, 6)

    assert "halving" not in result.method
    assert result.evaluations >= 3


def test_a_candidate_that_fails_screening_is_not_resurrected() -> None:
    matrix, target = _linear_problem(240)
    space = SearchSpace({"mode": ["broken", "a", "b", "c", "d", "e"]})

    def fit_predict(params: dict[str, object], start: int, end: int) -> np.ndarray:
        if params["mode"] == "broken":
            raise RuntimeError("did not converge")
        coefficients = np.linalg.lstsq(matrix[:start], target[:start], rcond=None)[0]
        return matrix[start:end] @ coefficients

    result = tune("screened_out", matrix, target, space, fit_predict, 6)

    assert result.params["mode"] != "broken"
    assert np.isfinite(result.score)


def test_mase_in_the_objective_is_measured_against_the_seasonal_walk() -> None:
    season = 4
    history = np.concatenate([np.array([10.0, 40.0, 10.0, 40.0]) + step * 2.0 for step in range(6)])
    actual = np.array([22.0, 52.0, 22.0, 52.0])
    predicted = actual + 3.0

    weights = {"mase": 1.0}
    against_history = blended_error(actual, predicted, weights, history, season)
    against_level = blended_error(actual, predicted, weights)

    assert np.isfinite(against_history)
    assert against_history != pytest.approx(against_level)


def test_too_little_history_for_mase_falls_back_rather_than_returning_nan() -> None:
    weights = {"mase": 1.0}
    actual = np.array([10.0, 20.0, 30.0])
    predicted = np.array([11.0, 19.0, 31.0])

    assert blended_error(actual, predicted, weights, np.array([5.0]), 12) == pytest.approx(
        blended_error(actual, predicted, weights)
    )


class TestStratifiedSampling:
    def test_every_value_of_every_parameter_is_tried(self) -> None:
        space = SearchSpace({"depth": [1, 2, 3, 4, 5], "rate": [0.1, 0.2, 0.3]})
        rng = np.random.default_rng(0)

        sampled = space.stratified(rng, 10)

        assert {params["depth"] for params in sampled} == {1, 2, 3, 4, 5}
        assert {params["rate"] for params in sampled} == {0.1, 0.2, 0.3}

    def test_it_asks_for_no_more_than_the_budget(self) -> None:
        space = SearchSpace({"a": list(range(10)), "b": list(range(10))})

        assert len(space.stratified(np.random.default_rng(0), 12)) <= 12

    def test_the_settings_it_returns_are_distinct(self) -> None:
        space = SearchSpace({"a": [1, 2], "b": [1, 2]})

        sampled = space.stratified(np.random.default_rng(0), 4)
        signatures = {tuple(sorted(params.items())) for params in sampled}

        assert len(signatures) == len(sampled)

    def test_the_same_seed_samples_the_same_way(self) -> None:
        space = SearchSpace({"a": [1, 2, 3], "b": [4, 5, 6]})

        first = space.stratified(np.random.default_rng(3), 6)
        second = space.stratified(np.random.default_rng(3), 6)

        assert first == second


class TestRefinement:
    @staticmethod
    def _bowl(space: SearchSpace, best: dict[str, object]):
        def distance(params: dict[str, object]) -> int:
            return sum(
                abs(list(values).index(params[key]) - list(values).index(best[key]))
                for key, values in space.choices.items()
            )

        return distance

    def test_it_walks_the_last_steps_to_the_optimum(self, monkeypatch) -> None:
        monkeypatch.setattr(settings, "tuning_max_evaluations", 60)
        space = SearchSpace(
            {
                "depth": [1, 2, 3, 4, 5, 6, 7, 8],
                "rate": [0.01, 0.02, 0.05, 0.1, 0.2, 0.3, 0.5, 0.8],
                "window": [4, 8, 12, 16, 20, 24, 28, 32],
            }
        )
        best = {"depth": 5, "rate": 0.1, "window": 20}
        distance = self._bowl(space, best)

        rng = np.random.default_rng(1)
        target = np.cumsum(rng.normal(10, 1, 300)) + 100.0
        matrix = np.column_stack([target, np.arange(300, dtype=float)])

        result = tune(
            "bowl",
            matrix,
            target,
            space,
            lambda params, start, end: target[start:end] + distance(params) * 3.0,
            horizon=12,
            metric_weights={"wmape": 1.0},
        )

        assert result.params == best
        assert result.method.endswith("_refined")

    def test_it_never_moves_to_something_worse(self) -> None:
        space = SearchSpace({"a": [1, 2, 3, 4, 5]})
        scored: dict[int, float] = {1: 5.0, 2: 4.0, 3: 3.0, 4: 9.0, 5: 9.0}

        params, score, spent = _refine(
            {"a": 3},
            3.0,
            space,
            lambda candidate, _splits: scored[int(candidate["a"])],
            [(0, 1)],
            allowance=4,
        )

        assert params == {"a": 3}
        assert score == 3.0
        assert spent > 0

    def test_it_stops_at_its_allowance_rather_than_polishing_forever(self) -> None:
        space = SearchSpace({key: list(range(9)) for key in ("a", "b", "c", "d")})
        calls = {"n": 0}

        def uphill(candidate: dict[str, object], _splits: list) -> float:
            calls["n"] += 1
            return float(sum(int(value) for value in candidate.values()))

        _params, _score, spent = _refine(
            dict.fromkeys("abcd", 0), 0.0, space, uphill, [(0, 1)], allowance=3
        )

        assert spent == 3
        assert calls["n"] == spent

    def test_neighbours_are_one_step_along_each_parameter(self) -> None:
        space = SearchSpace({"a": [1, 2, 3], "b": [10, 20]})

        around = _neighbours(space, {"a": 2, "b": 10})

        assert {"a": 1, "b": 10} in around
        assert {"a": 3, "b": 10} in around
        assert {"a": 2, "b": 20} in around
        assert len(around) == 3

    def test_an_edge_of_the_space_has_neighbours_on_one_side_only(self) -> None:
        space = SearchSpace({"a": [1, 2, 3]})

        assert _neighbours(space, {"a": 1}) == [{"a": 2}]
        assert _neighbours(space, {"a": 3}) == [{"a": 2}]


@pytest.mark.parametrize("cap", [1, 2, 5])
def test_the_evaluation_cap_bounds_every_setting_the_search_tries(cap, monkeypatch) -> None:
    monkeypatch.setattr(settings, "tuning_max_evaluations", cap)
    matrix, target = _linear_problem(300)
    space = SearchSpace(
        {"scale": [0.05, 0.2, 0.5, 0.8, 1.0, 1.3, 2.0, 5.0], "shift": [0.0, 0.1, 0.2, 0.3]}
    )
    calls: list[tuple] = []

    result = tune(
        f"capped_{cap}", matrix, target, space, _recorded_linear(matrix, target, calls), 6
    )

    tried = {signature for signature, _start, _end in calls}
    assert result.folds >= 2
    assert len(tried) == result.evaluations <= cap
    assert len(calls) == result.fits
    assert result.as_dict()["tuning_evaluation_cap"] == cap
    assert result.as_dict()["tuning_fits"] == result.fits


def test_each_setting_is_fitted_once_per_validation_window() -> None:
    matrix, target = _linear_problem(240)
    space = SearchSpace({"scale": [0.05, 0.2, 0.5, 0.8, 1.0, 1.3, 2.0, 5.0, 10.0, 20.0]})
    calls: list[tuple] = []
    fit_predict = _recorded_linear(matrix, target, calls)

    result = tune("reused", matrix, target, space, fit_predict, 6)

    assert result.method == "grid_halving_refined", "screening, scoring and refinement all ran"
    assert len(calls) == len(set(calls)) == result.fits

    splits = validation_splits(240, 6)
    rescored = [
        blended_error(target[start:end], fit_predict(result.params, start, end), None)
        for start, end in splits
    ]
    assert result.params["scale"] == 1.0
    assert result.score == pytest.approx(float(np.mean(rescored)))


def test_reused_fits_stay_inside_their_own_search() -> None:
    matrix, target = _linear_problem(240)
    space = SearchSpace({"scale": [0.5, 1.0, 2.0]})
    calls: list[tuple] = []
    fit_predict = _recorded_linear(matrix, target, calls)

    tune("earlier_window", matrix[:200], target[:200], space, fit_predict, 6)
    earlier = set(calls)
    tune("later_window", matrix, target, space, fit_predict, 6)
    later = set(calls) - earlier

    assert later, "a search over a different window fits its own folds"
    assert {(start, end) for _sig, start, end in later}.isdisjoint(
        {(start, end) for _sig, start, end in earlier}
    )


def test_the_objective_is_part_of_the_search() -> None:
    matrix, target = _linear_problem()
    space = SearchSpace({"scale": [0.1, 1.0]})

    def key(weights: dict[str, float] | None, season: int = 1) -> str:
        return cache_key("gbm", matrix, target, space, 6, weights, season)

    assert key({"mae": 1.0}) != key({"rmse": 1.0})
    assert key({"mase": 1.0}, season=4) != key({"mase": 1.0}, season=12)
    assert key(None) != key({"wmape": 0.5, "mase": 0.5})
    assert key({"mae": 1.0, "rmse": 0.5}) == key({"rmse": 0.5, "mae": 1.0})


def test_validation_windows_and_the_cap_are_part_of_the_search(monkeypatch) -> None:
    matrix, target = _linear_problem()
    space = SearchSpace({"scale": [0.1, 1.0]})
    before = cache_key("gbm", matrix, target, space, 6)

    monkeypatch.setattr(settings, "tuning_min_validation_rows", 20)
    wider_windows = cache_key("gbm", matrix, target, space, 6)
    monkeypatch.setattr(settings, "tuning_min_validation_rows", 6)
    monkeypatch.setattr(settings, "tuning_max_evaluations", 3)
    smaller_cap = cache_key("gbm", matrix, target, space, 6)

    assert len({before, wider_windows, smaller_cap}) == 3


def test_a_new_objective_searches_again_and_a_repeat_does_not() -> None:
    matrix, target = _linear_problem()
    space = SearchSpace({"scale": [0.1, 1.0, 10.0]})
    calls: list[tuple] = []
    fit_predict = _recorded_linear(matrix, target, calls)

    tune("objective", matrix, target, space, fit_predict, 6, metric_weights={"mae": 1.0})
    after_mae = len(calls)
    tune("objective", matrix, target, space, fit_predict, 6, metric_weights={"rmse": 1.0})
    after_rmse = len(calls)
    tune("objective", matrix, target, space, fit_predict, 6, metric_weights={"rmse": 1.0})

    assert after_rmse > after_mae
    assert len(calls) == after_rmse


def _monthly(n: int) -> tuple[np.ndarray, list[date]]:
    rng = np.random.default_rng(5)
    values = 100.0 + np.arange(n) * 1.5 + rng.normal(0, 2.0, n)
    periods = [date(2020 + (index // 12), index % 12 + 1, 1) for index in range(n)]
    return values, periods


@pytest.mark.parametrize("validation_rows", [6, 2])
def test_gradient_boosting_is_admitted_exactly_when_it_can_fit_and_tune(
    validation_rows, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "tuning_min_validation_rows", validation_rows)
    model = GradientBoostingForecaster(frequency=ForecastFrequency.MONTHLY)
    needed = model.min_observations

    assert gbm_minimum_rows() == max(settings.min_gbm_rows, validation_rows * 3)
    assert needed == 3 + gbm_minimum_rows()

    model.fit(*_monthly(needed))
    assert model.params["tuning_method"] != "defaults_short_history"
    assert model.params["tuning_folds"] >= 1

    with pytest.raises(ValueError, match=f"at least {gbm_minimum_rows()}"):
        GradientBoostingForecaster(frequency=ForecastFrequency.MONTHLY).fit(*_monthly(needed - 1))


def test_refinement_only_spends_what_the_cap_leaves(monkeypatch) -> None:
    space = SearchSpace({key: list(range(8)) for key in ("depth", "rate", "window")})
    rng = np.random.default_rng(1)
    target = np.cumsum(rng.normal(10, 1, 300)) + 100.0
    matrix = np.column_stack([target, np.arange(300, dtype=float)])

    def bowl(params: dict[str, object], start: int, end: int) -> np.ndarray:
        miss = sum(abs(int(params[key]) - 4) for key in space.choices)  # type: ignore[call-overload]
        return target[start:end] + miss * 3.0

    monkeypatch.setattr(settings, "tuning_max_evaluations", 24)
    capped = tune("capped_bowl", matrix, target, space, bowl, 12, {"wmape": 1.0})
    monkeypatch.setattr(settings, "tuning_max_evaluations", 60)
    roomy = tune("roomy_bowl", matrix, target, space, bowl, 12, {"wmape": 1.0})

    assert capped.evaluations == 24
    assert not capped.method.endswith("_refined")
    assert roomy.method.endswith("_refined")
    assert 24 < roomy.evaluations <= 60
