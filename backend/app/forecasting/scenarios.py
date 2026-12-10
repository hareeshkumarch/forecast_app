from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt
from scipy import stats
from scipy.optimize import isotonic_regression

from app.core.config import settings
from app.forecasting.backtest import BacktestResult

FloatArray = npt.NDArray[np.float64]


MIN_EMPIRICAL_RESIDUALS = 8

FALLBACK_VOLATILITY_WEIGHT = 0.75

MIN_RELATIVE_SIGMA = 1e-9

MIN_SIDE_SHARE = 0.1

GROWTH_PRIOR = 0.5

GROWTH_PRIOR_WEIGHT = 2.0


@dataclass(slots=True)
class IntervalBands:
    lower: FloatArray
    upper: FloatArray
    best_case: FloatArray
    base_case: FloatArray
    worst_case: FloatArray
    sigma_by_step: FloatArray
    method: str


def _residuals_by_step(result: BacktestResult, horizon: int) -> list[list[float]]:
    buckets: list[list[float]] = [[] for _ in range(horizon)]
    for fold in result.folds:
        for step, actual, predicted in zip(fold.steps(), fold.y_true, fold.y_pred, strict=False):
            if step > horizon:
                continue
            if not (np.isfinite(actual) and np.isfinite(predicted)):
                continue
            with np.errstate(over="ignore", invalid="ignore"):
                residual = actual - predicted
            if np.isfinite(residual):
                buckets[step - 1].append(residual)
    return buckets


def _growth_by_step(buckets: list[list[float]]) -> FloatArray:
    logs: list[float] = []
    scales: list[float] = []
    weights: list[float] = []
    for step, bucket in enumerate(buckets):
        values = np.asarray(bucket, dtype=float)
        values = values[np.isfinite(values)]
        if values.size < 2:
            continue
        rms = float(np.sqrt(np.mean(values**2)))
        if rms <= 0.0:
            continue
        logs.append(float(np.log(step + 1)))
        scales.append(rms)
        weights.append(float(values.size))

    exponent = GROWTH_PRIOR
    if len(scales) >= 2:
        x = np.asarray(logs, dtype=float)
        y = np.log(np.asarray(scales, dtype=float))
        w = np.asarray(weights, dtype=float)
        x_mean = float(np.average(x, weights=w))
        y_mean = float(np.average(y, weights=w))
        spread = float(np.sum(w * (x - x_mean) ** 2))
        if spread > 0.0:
            slope = float(np.sum(w * (x - x_mean) * (y - y_mean)) / spread)
            if np.isfinite(slope):
                observed = float(np.sum(w))
                exponent = (observed * slope + GROWTH_PRIOR_WEIGHT * GROWTH_PRIOR) / (
                    observed + GROWTH_PRIOR_WEIGHT
                )

    exponent = float(np.clip(exponent, 0.0, 1.0))
    return np.arange(1, len(buckets) + 1, dtype=float) ** exponent


def _one_step_equivalent(buckets: list[list[float]], growth: FloatArray) -> FloatArray:
    return np.asarray(
        [
            value / growth[step]
            for step, bucket in enumerate(buckets)
            for value in bucket
            if np.isfinite(value)
        ],
        dtype=float,
    )


def _rising(values: FloatArray) -> FloatArray:
    if values.size == 0:
        return values
    return np.asarray(isotonic_regression(values, increasing=True).x, dtype=float)


def _step_scale(history: FloatArray) -> float:
    finite = history[np.isfinite(history)]
    if finite.size < 2:
        return 0.0
    with np.errstate(over="ignore", invalid="ignore"):
        steps = np.abs(np.diff(finite))
    steps = steps[np.isfinite(steps)]
    if steps.size == 0:
        return 0.0
    scale = float(np.median(steps))
    if scale <= 0.0:
        scale = float(np.mean(steps))
    return scale if np.isfinite(scale) else 0.0


def _finite_band(values: FloatArray, fallback: FloatArray) -> FloatArray:
    return np.where(np.isfinite(values), values, fallback)


def _volatility_sigma(history: FloatArray, horizon: int) -> FloatArray:
    finite = history[np.isfinite(history)]

    scale = _step_scale(history)
    if scale <= 0.0 and finite.size:
        scale = float(np.max(np.abs(finite))) * 0.1

    return scale * FALLBACK_VOLATILITY_WEIGHT * np.sqrt(np.arange(1, horizon + 1))


def _movement_floor(history: FloatArray, horizon: int) -> FloatArray:
    scale = _step_scale(history)
    if scale <= 0.0:
        return np.zeros(horizon)
    return scale * FALLBACK_VOLATILITY_WEIGHT * np.sqrt(np.arange(1, horizon + 1))


def _sigma_by_step(
    result: BacktestResult,
    horizon: int,
    history: FloatArray,
    buckets: list[list[float]] | None = None,
) -> tuple[FloatArray, str]:
    buckets = _residuals_by_step(result, horizon) if buckets is None else buckets
    pooled = [value for bucket in buckets for value in bucket]

    if not pooled:
        return _volatility_sigma(history, horizon), "series_volatility"

    growth = _growth_by_step(buckets)
    unit = _one_step_equivalent(buckets, growth)
    pooled_sigma = float(np.std(unit, ddof=1)) if unit.size > 1 else abs(float(pooled[0]))
    if pooled_sigma == 0.0:
        pooled_sigma = float(np.mean(np.abs(unit))) or 1e-9

    sigmas = np.zeros(horizon)
    used_empirical = 0
    for step in range(horizon):
        bucket = buckets[step]
        if len(bucket) >= 3:
            sigmas[step] = float(np.std(bucket, ddof=1))
            used_empirical += 1
        else:
            sigmas[step] = pooled_sigma * growth[step]

    sigmas = _rising(sigmas)

    if len(pooled) < MIN_EMPIRICAL_RESIDUALS and history.size:
        sigmas = np.maximum(sigmas, _movement_floor(history, horizon))

    method = "empirical_per_step" if used_empirical >= horizon // 2 else "pooled_sqrt_scaled"
    return sigmas, method


def _spread_quantile(coverage: float, residual_count: int) -> float:
    probability = 0.5 + coverage / 2.0
    if residual_count < 2:
        return float(stats.norm.ppf(probability))
    return float(stats.t.ppf(probability, residual_count - 1))


def _conformal_bounds(residuals: FloatArray, coverage: float) -> tuple[float, float]:
    ordered = np.sort(residuals)
    n = ordered.size
    tail = (1.0 - coverage) / 2.0
    low_rank = int(np.floor((n + 1) * tail))
    high_rank = int(np.ceil((n + 1) * (1.0 - tail)))
    low = float(ordered[max(low_rank, 1) - 1])
    high = float(ordered[min(high_rank, n) - 1])
    return low, high


def _quantile_offsets(
    result: BacktestResult,
    horizon: int,
    coverage: float,
    buckets: list[list[float]] | None = None,
) -> tuple[FloatArray, FloatArray] | None:
    buckets = _residuals_by_step(result, horizon) if buckets is None else buckets
    pooled = np.array([value for bucket in buckets for value in bucket], dtype=float)
    if pooled.size < MIN_EMPIRICAL_RESIDUALS:
        return None

    lower = np.zeros(horizon)
    upper = np.zeros(horizon)

    growth = _growth_by_step(buckets)
    unit = _one_step_equivalent(buckets, growth)
    if unit.size == 0:
        return None
    pooled_low, pooled_high = _conformal_bounds(unit, coverage)

    if pooled_high - pooled_low <= 0:
        return None

    for step in range(horizon):
        bucket = np.array(buckets[step], dtype=float)
        if bucket.size >= MIN_EMPIRICAL_RESIDUALS:
            step_low, step_high = _conformal_bounds(bucket, coverage)
        else:
            spread = growth[step]
            step_low, step_high = pooled_low * spread, pooled_high * spread

        side = (step_high - step_low) * MIN_SIDE_SHARE
        lower[step] = min(step_low, -side)
        upper[step] = max(step_high, side)

    lower = -_rising(-lower)
    upper = _rising(upper)
    return lower, upper


def build_intervals(
    point_forecast: FloatArray,
    backtest: BacktestResult,
    confidence_level: float = 0.8,
    *,
    history: FloatArray | None = None,
    non_negative: bool = False,
) -> IntervalBands:
    point_forecast = np.asarray(point_forecast, dtype=float).ravel()
    if non_negative:
        point_forecast = np.maximum(point_forecast, 0.0)
    horizon = point_forecast.size
    past = (
        np.asarray(history, dtype=float).ravel()
        if history is not None
        else np.empty(0, dtype=float)
    )

    buckets = _residuals_by_step(backtest, horizon)
    sigmas, method = _sigma_by_step(backtest, horizon, past, buckets)
    residual_count = sum(len(bucket) for bucket in buckets)

    scenario_confidence = settings.scenario_confidence
    empirical = _quantile_offsets(backtest, horizon, confidence_level, buckets)
    scenario = _quantile_offsets(backtest, horizon, scenario_confidence, buckets)

    if empirical is not None and scenario is not None:
        interval_low, interval_high = empirical
        scenario_low, scenario_high = scenario
        method = "empirical_quantiles"
    else:
        z_interval = _spread_quantile(confidence_level, residual_count)
        z_scenario = _spread_quantile(scenario_confidence, residual_count)
        interval_low, interval_high = -z_interval * sigmas, z_interval * sigmas
        scenario_low, scenario_high = -z_scenario * sigmas, z_scenario * sigmas

    scenario_low = np.minimum(scenario_low, interval_low)
    scenario_high = np.maximum(scenario_high, interval_high)

    lower = point_forecast + interval_low
    upper = point_forecast + interval_high
    worst = point_forecast + scenario_low
    best = point_forecast + scenario_high

    if method != "no_residuals":
        level = float(np.max(np.abs(point_forecast))) if point_forecast.size else 0.0
        floor = level * MIN_RELATIVE_SIGMA
        collapsed = (upper - lower <= 0.0) & (np.abs(interval_high - interval_low) > 0.0)
        if floor > 0.0 and collapsed.any():
            lower = np.where(collapsed, point_forecast - floor, lower)
            upper = np.where(collapsed, point_forecast + floor, upper)
            worst = np.minimum(worst, lower)
            best = np.maximum(best, upper)

    if non_negative:
        lower = np.maximum(lower, 0.0)
        upper = np.maximum(upper, lower)
        worst = np.clip(worst, 0.0, lower)
        best = np.maximum(best, upper)

    lower = np.minimum(_finite_band(lower, point_forecast), point_forecast)
    upper = np.maximum(_finite_band(upper, point_forecast), point_forecast)
    worst = np.minimum(_finite_band(worst, lower), lower)
    best = np.maximum(_finite_band(best, upper), upper)
    sigmas = _finite_band(sigmas, np.zeros_like(sigmas))

    return IntervalBands(
        lower=lower,
        upper=upper,
        best_case=best,
        base_case=point_forecast.copy(),
        worst_case=worst,
        sigma_by_step=sigmas,
        method=method,
    )
