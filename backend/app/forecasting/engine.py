from __future__ import annotations

import multiprocessing
import time
from collections.abc import Callable
from concurrent.futures import (
    FIRST_COMPLETED,
    Future,
    ProcessPoolExecutor,
    ThreadPoolExecutor,
    wait,
)
from dataclasses import dataclass, field, replace
from datetime import date
from threading import Lock
from typing import Any, TypedDict

import numpy as np
import numpy.typing as npt

from app.core.budget import RunTimings, Stage
from app.core.config import settings
from app.core.logging import get_logger
from app.forecasting import combination
from app.forecasting.backtest import (
    BacktestPlan,
    BacktestResult,
    FitBudget,
    ModelFactory,
    _diverged,
    mase_baseline,
    nonnegative_target,
    plan_backtest,
    run_backtest,
    training_start,
    with_scheme,
)
from app.forecasting.calibration import (
    CoveragePoint,
    HeldOutPoint,
    Interval,
    apply_halfwidths,
    calibrate,
    realised_coverage,
)
from app.forecasting.deadline import fitting_until
from app.forecasting.decomposition import Driver, decompose_drivers
from app.forecasting.diagnostics import (
    SeriesProfile,
    detect_changepoints,
    minimum_history,
    profile_series,
)
from app.forecasting.drivers import (
    STOCKED_OUT_BELOW,
    DriverLink,
    DriverPanel,
    DriverSource,
    KnownFuture,
    describe,
)
from app.forecasting.frequency import future_periods
from app.forecasting.hierarchy import (
    Node,
    all_non_negative,
    build_tree,
    coherence_gap,
    path_of,
    reconcile_to_total,
    reconcile_tree,
    walk,
    weighted_means,
)
from app.forecasting.metrics import accuracy_from_wmape, forecast_value_add
from app.forecasting.models import (
    EnsembleForecaster,
    Forecaster,
    build_candidate,
    build_candidates,
    unavailable_models,
)
from app.forecasting.preparation import Preparation, impute_censored
from app.forecasting.routing import BASELINE_MODELS, route
from app.forecasting.scenarios import IntervalBands, build_intervals
from app.forecasting.selection import (
    ScoredCandidate,
    Selection,
    compare_on_common_windows,
    metric_weights_for,
    select_model,
)
from app.forecasting.transforms import TransformedForecaster, build_transform
from app.models.enums import ForecastFrequency, MeasureAggregation, ModelKind, SeriesStatus

_SPAWN = multiprocessing.get_context("spawn")

FloatArray = npt.NDArray[np.float64]

logger = get_logger(__name__)

SCALABLE_FRACTION = 1e-6

PROGRESS_TICK_SECONDS = 2.0
IN_FLIGHT_SHARE = 0.9

RECONCILABLE_AGGREGATIONS = frozenset({MeasureAggregation.SUM, MeasureAggregation.MEAN})
MIN_EXPECTED_OBSERVATIONS = 1e-3


@dataclass(slots=True)
class SeriesInput:
    periods: list[date]
    values: list[float]
    weights: list[float] | None = None


@dataclass(slots=True)
class SegmentInput:
    label: str
    current_total: float
    prior_total: float | None
    series: list[float] = field(default_factory=list)
    periods: list[date] = field(default_factory=list)
    values: list[float] = field(default_factory=list)
    key: dict[str, str] = field(default_factory=dict)
    counts: list[int] = field(default_factory=list)
    stocked_out: list[bool] | None = None


@dataclass(slots=True)
class ForecastInput:
    series: SeriesInput
    frequency: ForecastFrequency
    horizon: int
    confidence_level: float = 0.8
    regions: list[SegmentInput] = field(default_factory=list)
    categories: list[SegmentInput] = field(default_factory=list)
    quantity: list[float] | None = None
    max_folds: int | None = None
    metric_weights: dict[str, float] | None = None
    model_options: dict[str, object] | None = None
    quality: dict[str, object] = field(default_factory=dict)
    drivers: dict[str, list[float]] = field(default_factory=dict)
    known_future: KnownFuture | None = None
    stocked_out: list[bool] | None = None
    target_label: str = "the total"
    preparation: Preparation = field(default_factory=Preparation)
    aggregation: MeasureAggregation = MeasureAggregation.SUM


@dataclass(slots=True)
class SegmentOutput:
    label: str
    forecast_value: float
    prior_year_value: float | None
    change_vs_last_year: float | None
    accuracy: float | None
    share: float
    model: str | None = None
    accuracy_measured: bool = False


@dataclass(slots=True)
class ForecastOutput:
    selected_model: ModelKind
    selection_rationale: str
    scoring_rule: str
    used_fallback: bool
    fallback_reason: str | None

    history_periods: list[date]
    history_values: list[float]
    fitted_values: list[float | None]

    forecast_periods: list[date]
    point_forecast: list[float]
    lower_bound: list[float]
    upper_bound: list[float]
    best_case: list[float]
    base_case: list[float]
    worst_case: list[float]

    metrics: dict[str, float]
    candidates: list[CandidateRow]
    interval_method: str
    diagnostics: dict[str, object] = field(default_factory=dict)
    timings: RunTimings = field(default_factory=RunTimings)

    regions: list[SegmentOutput] = field(default_factory=list)
    categories: list[SegmentOutput] = field(default_factory=list)
    drivers: list[Driver] = field(default_factory=list)
    leading_columns: list[DriverLink] = field(default_factory=list)


class CandidateRow(TypedDict):
    model: str
    rank: int
    selected: bool
    mae: float | None
    rmse: float | None
    smape: float | None
    wmape: float | None
    mase: float | None
    winkler: float | None
    score: float | None
    folds: int
    fit_seconds: float
    params: dict[str, object]
    failed: bool
    failure_reason: str | None
    folds_planned: int
    folds_failed: int
    folds_unconverged: int
    budget_seconds: float | None
    stopped_by_budget: bool


class InsufficientDataError(Exception):
    pass


TRANSFORMABLE = {
    ModelKind.HOLT_WINTERS,
    ModelKind.THETA,
    ModelKind.SARIMAX,
    ModelKind.GRADIENT_BOOSTING,
}

WindowKey = tuple[int, date, date]


@dataclass(slots=True)
class WindowFeatureCache:
    profiles: dict[WindowKey, SeriesProfile] = field(default_factory=dict)
    panels: dict[WindowKey, DriverPanel] = field(default_factory=dict)
    lock: Lock = field(default_factory=Lock)

    def profile_for(
        self,
        key: WindowKey,
        values: FloatArray,
        frequency: ForecastFrequency,
    ) -> SeriesProfile:
        with self.lock:
            cached = self.profiles.get(key)
            if cached is None:
                cached = profile_series(values, frequency)
                self.profiles[key] = cached
            return cached

    def panel_for(
        self,
        key: WindowKey,
        source: DriverSource,
        values: FloatArray,
        periods: list[date],
    ) -> DriverPanel:
        with self.lock:
            cached = self.panels.get(key)
            if cached is None:
                cached = source.panel_for(values, periods)
                self.panels[key] = cached
            return cached


def _make_factory(
    kind: ModelKind,
    frequency: ForecastFrequency,
    options: dict[str, object] | None,
    drivers: DriverSource | None = None,
    feature_cache: WindowFeatureCache | None = None,
) -> ModelFactory:
    shape_cache: dict[str, object] = {}

    def factory(y_train: FloatArray, periods_train: list[date]) -> Forecaster:
        key = (len(periods_train), periods_train[0], periods_train[-1])
        window_profile = (
            feature_cache.profile_for(key, y_train, frequency)
            if feature_cache is not None
            else profile_series(y_train, frequency)
        )
        panel = (
            feature_cache.panel_for(key, drivers, y_train, periods_train)
            if feature_cache is not None and drivers is not None
            else drivers.panel_for(y_train, periods_train)
            if drivers is not None
            else None
        )
        model = build_candidate(kind, frequency, options, window_profile, panel, shape_cache)
        if kind in TRANSFORMABLE:
            return TransformedForecaster(model, build_transform(y_train, window_profile))
        return model

    return factory


@dataclass(frozen=True, slots=True)
class _Backtester:
    observed: FloatArray
    periods: list[date]
    frequency: ForecastFrequency
    weights: FloatArray | None
    confidence_level: float
    preparation: Preparation
    censored: npt.NDArray[np.bool_] | None
    model_options: dict[str, object]
    source: DriverSource
    feature_cache: WindowFeatureCache

    def factory(self, kind: ModelKind) -> ModelFactory:
        return _make_factory(
            kind, self.frequency, self.model_options, self.source, self.feature_cache
        )

    def __call__(
        self,
        kind: ModelKind,
        plan: BacktestPlan,
        *,
        budget: FitBudget | None = None,
        impute: bool = True,
    ) -> BacktestResult:
        return run_backtest(
            self.factory(kind),
            kind,
            self.observed,
            self.periods,
            plan,
            self.frequency,
            self.weights,
            self.confidence_level,
            prepare=self.preparation,
            budget=budget,
            censored=self.censored,
            impute=impute,
        )

    def drawing_on(self, source: DriverSource) -> _Backtester:
        return replace(self, source=source, feature_cache=WindowFeatureCache())


class _InFlight:
    __slots__ = ("_done", "_lanes", "_lock", "_running", "_total")

    def __init__(self, total: int, lanes: int) -> None:
        self._total = total
        self._lanes = lanes
        self._lock = Lock()
        self._running: list[str] = []
        self._done = 0

    @staticmethod
    def _name(kind: ModelKind) -> str:
        return kind.value.replace("_", " ")

    def opening(self) -> str:
        return (
            f"Backtesting {self._total} candidate models, {self._lanes} at a time "
            f"({self._total - self._lanes} waiting their turn)."
            if self._total > self._lanes
            else f"Backtesting {self._total} candidate models, all at once."
        )

    def started(self, kind: ModelKind) -> None:
        with self._lock:
            self._running.append(self._name(kind))

    def finished(self, kind: ModelKind) -> None:
        with self._lock:
            self._done += 1
            name = self._name(kind)
            if name in self._running:
                self._running.remove(name)

    def line(self, kind: ModelKind) -> str:
        with self._lock:
            done, running = self._done, list(self._running)
        finished = f"Backtested {self._name(kind)} ({done} of {self._total})"
        if not running:
            return f"{finished}."
        queued = self._total - done - len(running)
        tail = f"; {queued} still to start" if queued > 0 else ""
        return f"{finished}. Fitting {' and '.join(sorted(running))}{tail}."


def _backtest_candidate(
    args: tuple[
        ModelKind,
        ForecastFrequency,
        dict[str, object],
        DriverSource | None,
        FloatArray,
        list[date],
        BacktestPlan,
        FloatArray | None,
        float,
        Preparation | None,
        FitBudget | None,
        npt.NDArray[np.bool_] | None,
    ],
) -> BacktestResult:
    (
        kind,
        frequency,
        options,
        source,
        observed,
        periods,
        plan,
        weights,
        level,
        prepare,
        budget,
        censored,
    ) = args
    return run_backtest(
        _make_factory(kind, frequency, options, source),
        kind,
        observed,
        periods,
        plan,
        frequency,
        weights,
        level,
        prepare=prepare,
        budget=budget,
        censored=censored,
    )


def censored_mask(stocked_out: list[bool] | None, size: int) -> npt.NDArray[np.bool_] | None:
    if not stocked_out or len(stocked_out) != size or not any(stocked_out):
        return None
    return np.asarray(stocked_out, dtype=bool)


def _scores(result: BacktestResult) -> dict[str, object]:
    return {"wmape": _finite(result.wmape), "mase": _finite(result.mase), "folds": result.n_folds}


def _columns_used(model: Forecaster, panel: DriverPanel) -> list[DriverLink]:
    if not panel:
        return []

    params = model.params
    used = params.get("drivers_used")
    if not isinstance(used, list) or not used:
        return []

    return [link for link in panel.links if any(link.name in str(entry) for entry in used)]


ProgressCallback = Callable[[str, float, int, str], None]


def _in_flight_share(elapsed: float, budget_seconds: float) -> float:
    if budget_seconds <= 0:
        return 0.0
    return min(IN_FLIGHT_SHARE, max(0.0, elapsed) / budget_seconds)


def _ticking_line(running: dict[str, float], completed: int, total: int) -> str:
    names = " and ".join(sorted(running))
    longest = max(running.values(), default=0.0)
    queued = total - completed - len(running)
    tail = f"; {queued} still to start" if queued > 0 else ""
    return (
        f"Fitting {names}, {longest:.0f}s so far "
        f"({completed} of {total} candidate models done{tail})."
    )


def _collect(
    futures: dict[Future[BacktestResult], int],
    total: int,
    lanes: int,
    names: list[str],
    on_done: Callable[[int, int], None],
    on_tick: Callable[[float, str], None],
    clock: Callable[[], float] = time.monotonic,
    tick_seconds: float = PROGRESS_TICK_SECONDS,
) -> list[BacktestResult]:
    results: list[BacktestResult | None] = [None] * total
    pending: set[Future[BacktestResult]] = set(futures)
    started: dict[Future[BacktestResult], float] = {}
    completed = 0
    budget_seconds = settings.forecast_candidate_budget_seconds

    while pending:
        finished, pending = wait(pending, timeout=tick_seconds, return_when=FIRST_COMPLETED)
        for future in finished:
            index = futures[future]
            results[index] = future.result()
            started.pop(future, None)
            completed += 1
            on_done(completed, index)
        if finished or not pending:
            continue

        now = clock()
        for future in sorted(pending, key=futures.__getitem__):
            if future not in started and future.running() and len(started) < lanes:
                started[future] = now
        if not started:
            continue

        elapsed = {future: now - since for future, since in started.items()}
        share = sum(_in_flight_share(seconds, budget_seconds) for seconds in elapsed.values())
        running = {names[futures[future]]: seconds for future, seconds in elapsed.items()}
        on_tick(completed + share, _ticking_line(running, completed, total))

    return [result for result in results if result is not None]


def _backtest_candidates(
    candidates: list[Forecaster],
    evaluate: Callable[[Forecaster], BacktestResult],
    work: list[tuple[Any, ...]],
    progress_callback: ProgressCallback | None,
) -> list[BacktestResult]:
    total = len(candidates)
    names = [_InFlight._name(candidate.kind) for candidate in candidates]

    def announce(done: float, label: str) -> None:
        if progress_callback is not None:
            progress_callback("backtesting", done, total, label)

    model_workers = min(settings.forecast_model_concurrency, total)
    lanes = min(settings.forecast_candidate_workers, total)

    if model_workers > 1:
        watch = _InFlight(total, model_workers)
        announce(0, watch.opening())

        def run_candidate(candidate: Forecaster) -> BacktestResult:
            watch.started(candidate.kind)
            try:
                return evaluate(candidate)
            finally:
                watch.finished(candidate.kind)

        with ThreadPoolExecutor(
            max_workers=model_workers,
            thread_name_prefix="forecast-model",
        ) as pool:
            threaded = {
                pool.submit(run_candidate, candidate): index
                for index, candidate in enumerate(candidates)
            }
            return _collect(
                threaded,
                total,
                model_workers,
                names,
                lambda done, index: announce(done, watch.line(candidates[index].kind)),
                announce,
            )

    if lanes > 1:
        announce(0, f"Backtesting {total} candidate models...")
        with ProcessPoolExecutor(max_workers=lanes, mp_context=_SPAWN) as process_pool:
            queued = {
                process_pool.submit(_backtest_candidate, item): index
                for index, item in enumerate(work)
            }
            return _collect(
                queued,
                total,
                lanes,
                names,
                lambda done, _index: announce(
                    done, f"Backtested {done} of {total} candidate models."
                ),
                announce,
            )

    serial: list[BacktestResult] = []
    for index, candidate in enumerate(candidates, start=1):
        name = candidate.kind.value.replace("_", " ")
        announce(index - 1, f"Backtesting {name} ({index} of {total})...")
        serial.append(evaluate(candidate))
        announce(index, f"Backtested {index} of {total} candidate models.")
    return serial


def _training_policy(
    winner: ScoredCandidate,
    plan: BacktestPlan,
    backtest: _Backtester,
    budget: FitBudget | None,
    weights: dict[str, float],
    progress_callback: ProgressCallback | None,
) -> tuple[BacktestPlan, list[str]]:
    kind = winner.result.model
    if progress_callback is not None:
        progress_callback(
            "fitting",
            0,
            1,
            f"Checking whether {kind.value.replace('_', ' ')} forecasts better "
            "from recent history or from all of it...",
        )
    challenger_plan = with_scheme(plan, "expanding" if plan.scheme == "rolling" else "rolling")
    challenger = backtest(kind, challenger_plan, budget=budget)
    if challenger.failed:
        return plan, [plan.scheme]
    preferred = _preferred_policy(winner.result, challenger, weights)
    if preferred is not None:
        winner.result = preferred
        return challenger_plan, [plan.scheme, challenger_plan.scheme]
    return plan, [plan.scheme, challenger_plan.scheme]


def _winner_metrics(
    winner: BacktestResult,
    point_forecast: FloatArray,
    bands: IntervalBands,
    recorded: FloatArray,
    profile: SeriesProfile,
    results: list[BacktestResult],
) -> dict[str, float]:
    return {
        "mae": winner.mae,
        "rmse": winner.rmse,
        "smape": winner.smape,
        "wmape": winner.wmape,
        "mase": winner.mase,
        "accuracy": accuracy_from_wmape(winner.wmape),
        "forecast_total": float(np.sum(point_forecast)),
        "best_case_total": float(np.sum(bands.best_case)),
        "worst_case_total": float(np.sum(bands.worst_case)),
        "history_total": float(np.nansum(recorded)),
        "backtest_folds": float(winner.n_folds),
        "seasonal_period": float(profile.seasonal_period),
        "seasonal_strength": round(profile.seasonal_strength * 100.0, 2),
        "forecast_value_add": _value_add(results, winner),
    }


def _planned_report(
    known: KnownFuture,
    panel: DriverPanel,
    used: list[str],
    winner: BacktestResult,
    without: dict[str, object] | None,
) -> dict[str, object]:
    return {
        "requested": sorted(known.vintages),
        "offered": [link.name for link in panel.links if link.lag == 0],
        "used": used,
        "versions": known.versions,
        "with": _scores(winner),
        "without": without,
    }


def _stockout_report(
    censored: npt.NDArray[np.bool_],
    periods: list[date],
    plan: BacktestPlan,
    winner: BacktestResult,
    as_recorded: dict[str, object] | None,
) -> dict[str, object]:
    flagged = np.flatnonzero(censored)
    return {
        "periods": int(censored.sum()),
        "first": periods[int(flagged[0])].isoformat(),
        "last": periods[int(flagged[-1])].isoformat(),
        "below_availability": STOCKED_OUT_BELOW,
        "training_imputed": int(censored.sum()),
        "validation_excluded": _validation_excluded(plan, censored),
        "imputed": _scores(winner),
        "as_recorded": as_recorded,
    }


def _stockout_note(censored: npt.NDArray[np.bool_] | None) -> str:
    if censored is None:
        return ""
    return (
        f"{int(censored.sum())} period(s) were out of stock, so their sales were read as a "
        "floor on demand rather than as demand, and no backtest was scored on them."
    )


def run_forecast(
    payload: ForecastInput, progress_callback: ProgressCallback | None = None
) -> ForecastOutput:
    observed = np.asarray(payload.series.values, dtype=float)
    censored = censored_mask(payload.stocked_out, observed.size)
    recorded = payload.preparation.apply(observed)
    values = (
        payload.preparation.apply(impute_censored(observed, censored))
        if censored is not None
        else recorded
    )
    periods = list(payload.series.periods)
    weights = (
        np.asarray(payload.series.weights, dtype=float)
        if payload.series.weights is not None
        else None
    )

    if values.size < 2:
        raise InsufficientDataError(
            f"Only {values.size} observation(s) after aggregation; at least 2 are required."
        )

    frequency = payload.frequency
    horizon = payload.horizon

    timings = RunTimings()
    with timings.measure(Stage.CLASSIFY):
        profile = profile_series(values, frequency)
    floor = minimum_history(profile)

    scoring_weights = payload.metric_weights or metric_weights_for(profile.intermittent)
    model_options = {**(payload.model_options or {}), "metric_weights": scoring_weights}

    source = DriverSource(
        periods=periods,
        columns={name: np.asarray(column, dtype=float) for name, column in payload.drivers.items()},
        horizon=horizon,
        frequency=frequency,
        known=payload.known_future,
    )
    with timings.measure(Stage.FEATURES):
        panel = source.panel_for(values, periods)

    full_window = (len(periods), periods[0], periods[-1])
    feature_cache = WindowFeatureCache(
        profiles={full_window: profile},
        panels={full_window: panel},
    )

    backtest = _Backtester(
        observed=observed,
        periods=periods,
        frequency=frequency,
        weights=weights,
        confidence_level=payload.confidence_level,
        preparation=payload.preparation,
        censored=censored,
        model_options=model_options,
        source=source,
        feature_cache=feature_cache,
    )

    used_fallback = False
    fallback_reason: str | None = None

    plan = plan_backtest(
        values.size,
        horizon,
        frequency,
        max_folds=payload.max_folds,
        seasonal_period=profile.seasonal_period,
        mase_lag=profile.mase_lag,
    )

    if values.size < floor or plan.n_folds == 0:
        used_fallback = True
        fallback_reason = _fallback_reason(values.size, floor, frequency, plan.n_folds, profile)
        candidates = [
            build_candidate(_baseline_kind(profile, values.size), frequency, model_options, profile)
        ]
    else:
        candidates = build_candidates(frequency, model_options, profile, panel)

    fit_started = time.perf_counter()
    budget = FitBudget.starting_now(
        settings.forecast_candidate_budget_seconds, settings.forecast_fit_budget_seconds
    )

    def budget_for(kind: ModelKind) -> FitBudget | None:
        return None if kind in BASELINE_MODELS else budget

    def evaluate_candidate(candidate: Forecaster) -> BacktestResult:
        return backtest(candidate.kind, plan, budget=budget_for(candidate.kind))

    work = [
        (
            candidate.kind,
            frequency,
            model_options,
            source,
            observed,
            periods,
            plan,
            weights,
            payload.confidence_level,
            payload.preparation,
            budget_for(candidate.kind),
            censored,
        )
        for candidate in candidates
    ]

    results = _backtest_candidates(candidates, evaluate_candidate, work, progress_callback)

    if any(r.stopped_by_budget for r in results) and all(r.failed for r in results):
        baseline = _baseline_kind(profile, values.size)
        used_fallback = True
        fallback_reason = (
            "Every model this run was allowed to try ran past its time budget, so the "
            f"forecast falls back to a {baseline.value.replace('_', ' ')} baseline."
        )
        results.append(backtest(baseline, plan))

    windows = compare_on_common_windows(results)
    combined = combination.blend(
        results,
        insample=mase_baseline(observed, plan, payload.preparation),
        seasonal_lag=plan.mase_lag,
        confidence_level=payload.confidence_level,
    )
    if combined is not None:
        results.append(combined.result)
    timings.record(Stage.FIT, time.perf_counter() - fit_started)

    for kind, status in unavailable_models().items():
        results.append(BacktestResult(model=kind, failed=True, failure_reason=status.reason))

    cps = payload.model_options.get("complexity_penalty_scale") if payload.model_options else None
    penalty_scale = (
        float(cps) if isinstance(cps, int | float) and not isinstance(cps, bool) else None
    )
    selection = select_model(
        results,
        metric_weights=scoring_weights,
        n_observations=int(values.size),
        complexity_penalty_scale=penalty_scale,
        windows=windows,
    )
    if selection.winner is None:
        raise InsufficientDataError(
            "No candidate model could be fitted to this series. "
            + (fallback_reason or "Check that the target column contains numeric values.")
        )

    winner_kind = selection.winner.result.model
    training, policies = (
        _training_policy(
            selection.winner,
            plan,
            backtest,
            budget_for(winner_kind),
            scoring_weights,
            progress_callback,
        )
        if winner_kind is not ModelKind.ENSEMBLE and not used_fallback
        else (plan, [plan.scheme])
    )

    start = training_start(training, values.size)
    train_values = (
        payload.preparation.apply(
            impute_censored(observed[start:], None if censored is None else censored[start:])
        )
        if start
        else values
    )
    train_periods = periods[start:]

    if progress_callback is not None:
        progress_callback(
            "fitting",
            0,
            1,
            f"Fitting {winner_kind.value.replace('_', ' ')} on "
            + (f"the latest {train_values.size} periods..." if start else "the full history..."),
        )
    final_model: Forecaster
    if winner_kind is ModelKind.ENSEMBLE and combined is not None:

        def build_member(
            member: ModelKind, window: FloatArray, window_periods: list[date]
        ) -> Forecaster:
            return backtest.factory(member)(window, window_periods)

        final_model = EnsembleForecaster(
            frequency,
            profile,
            members=combined.members,
            weights=combined.weights,
            member_builder=build_member,
        )
    else:
        final_model = backtest.factory(winner_kind)(train_values, train_periods)

    forecast_index = future_periods(periods[-1], horizon, frequency)
    non_negative = nonnegative_target(values)

    def serve(model: Forecaster) -> FloatArray:
        search_until = (
            None
            if model.kind in BASELINE_MODELS
            else time.monotonic() + settings.forecast_candidate_budget_seconds
        )
        with fitting_until(search_until, interrupts=False):
            model.fit(train_values, train_periods)
        with timings.measure(Stage.PREDICT):
            predicted = np.asarray(model.predict(horizon, forecast_index), dtype=float).ravel()
        if predicted.size != horizon:
            raise ValueError(f"it returned {predicted.size} of the {horizon} periods asked for")
        if not np.all(np.isfinite(predicted)):
            raise ValueError("it returned values that are not finite numbers")
        return np.maximum(predicted, 0.0) if non_negative else predicted

    final_started = time.perf_counter()
    try:
        point_forecast = serve(final_model)
        divergence = (
            None if winner_kind is ModelKind.NAIVE else _diverged(point_forecast, train_values)
        )
        problem = (
            None
            if divergence is None
            else f"its forecast over the full history was not plausible. {divergence}"
        )
    except Exception as exc:
        problem = f"could not forecast from its training window ({type(exc).__name__}: {exc})."

    served_fallback: dict[str, object] | None = None
    if problem is not None:
        if winner_kind is ModelKind.NAIVE:
            raise InsufficientDataError(f"The naive baseline {problem}")
        logger.warning("Winner %s could not be served (%s); using naive.", winner_kind, problem)
        used_fallback = True
        fallback_reason = (
            f"{winner_kind.value} won the backtest but {problem} Fell back to a naive baseline."
        )
        backtest_winner = winner_kind
        winner_kind = ModelKind.NAIVE
        final_model = build_candidate(winner_kind, frequency, model_options, profile)
        try:
            point_forecast = serve(final_model)
        except Exception as exc:
            raise InsufficientDataError(
                f"{backtest_winner.value} won the backtest but {problem} The naive baseline "
                f"could not forecast either ({type(exc).__name__}: {exc})."
            ) from exc

        measured = next(
            (r for r in results if r.model is ModelKind.NAIVE and not r.failed and r.folds),
            None,
        ) or backtest(ModelKind.NAIVE, plan)
        _serve_instead(selection, measured)
        served_fallback = {
            "won_backtest": backtest_winner.value,
            "served": winner_kind.value,
            "measured": not measured.failed,
        }

    final_seconds = time.perf_counter() - final_started
    winner_params = dict(final_model.params)
    if winner_params:
        selection.winner.result.params = winner_params

    if progress_callback is not None:
        progress_callback("fitting", 1, 1, "Selected model fitted; preparing results...")

    if progress_callback is not None:
        progress_callback("building_outputs", 0, 1, "Building intervals and segment forecasts...")

    winner_result = selection.winner.result
    with timings.measure(Stage.CALIBRATE):
        bands: IntervalBands = build_intervals(
            point_forecast,
            winner_result,
            confidence_level=payload.confidence_level,
            history=values,
            non_negative=non_negative,
        )
        interval_check = _interval_check(
            winner_result,
            training,
            values,
            payload.confidence_level,
            non_negative,
            profile.demand_class,
        )

    metrics = _winner_metrics(winner_result, point_forecast, bands, recorded, profile, results)

    fitted = _in_sample_fit(values, final_model, winner_kind, profile, start)

    changepoints = detect_changepoints(values)
    changepoint_note = _changepoint_note(changepoints, periods, len(values)) if changepoints else ""

    drivers = decompose_drivers(
        values,
        point_forecast,
        frequency,
        quantity=np.asarray(payload.quantity, dtype=float) if payload.quantity else None,
    )

    requested_models = model_options.get("candidate_models")
    segment_settings = LeafSettings.chosen(
        [str(model) for model in requested_models] if isinstance(requested_models, list) else None,
        payload.metric_weights,
        penalty_scale,
    )
    regions, categories = (
        _forecast_segments(
            group,
            point_forecast,
            winner_result,
            frequency,
            horizon,
            payload.max_folds,
            payload.confidence_level,
            payload.preparation,
            payload.aggregation,
            segment_settings,
        )
        for group in (payload.regions, payload.categories)
    )

    if progress_callback is not None:
        progress_callback("building_outputs", 1, 1, "Forecast outputs are ready to store.")

    leading = _columns_used(final_model, panel)
    comparable = not used_fallback and winner_kind is not ModelKind.ENSEMBLE

    def rerun(drivers: DriverSource, *, impute: bool = True) -> dict[str, object]:
        return _scores(backtest.drawing_on(drivers)(winner_kind, training, impute=impute))

    planned_used = [link.name for link in leading if link.lag == 0]
    planned_report = (
        _planned_report(
            payload.known_future,
            panel,
            planned_used,
            winner_result,
            rerun(source.without_known()) if planned_used and comparable else None,
        )
        if payload.known_future is not None
        else None
    )
    stockout_report = (
        _stockout_report(
            censored,
            periods,
            plan,
            winner_result,
            rerun(source, impute=False) if comparable else None,
        )
        if censored is not None
        else None
    )

    rationale = " ".join(
        part
        for part in (
            fallback_reason if used_fallback else None,
            selection.rationale,
            describe(leading, frequency, payload.target_label),
            _stockout_note(censored),
            changepoint_note,
            _training_note(training, policies, train_values.size, start),
        )
        if part
    )

    return ForecastOutput(
        leading_columns=leading,
        selected_model=winner_kind,
        selection_rationale=rationale,
        scoring_rule=selection.scoring_rule,
        used_fallback=used_fallback,
        fallback_reason=fallback_reason,
        history_periods=periods,
        history_values=[float(v) for v in recorded],
        fitted_values=fitted,
        forecast_periods=forecast_index,
        point_forecast=[float(v) for v in point_forecast],
        lower_bound=[float(v) for v in bands.lower],
        upper_bound=[float(v) for v in bands.upper],
        best_case=[float(v) for v in bands.best_case],
        base_case=[float(v) for v in bands.base_case],
        worst_case=[float(v) for v in bands.worst_case],
        metrics=metrics,
        candidates=[_candidate_row(c) for c in selection.candidates],
        interval_method=bands.method,
        diagnostics={
            **profile.as_dict(),
            "backtest_scheme": training.scheme,
            "training_window": {
                "scheme": training.scheme,
                "observations": int(train_values.size),
                "start": train_periods[0].isoformat(),
                "cutoff": train_periods[-1].isoformat(),
                "policies_compared": policies,
            },
            "final_configuration": {
                "model": winner_kind.value,
                "params": dict(final_model.params),
            },
            "folds": plan.n_folds,
            "requested_folds": payload.max_folds or settings.forecast_max_folds,
            "served_fallback": served_fallback,
            "fit_budget": _fit_budget_report(results, winner_kind, final_seconds),
            "compared_windows": selection.windows.compared,
            "requested_horizon": horizon,
            "validated_horizon": plan.horizon,
            "changepoints": [periods[index].isoformat() for index in changepoints],
            "quality": payload.quality,
            "routing": route(profile).as_dict(),
            "timings": timings.as_dict(),
            "interval_check": interval_check,
            "segment_settings": segment_settings.to_dict() if regions or categories else None,
            **({"planned_drivers": planned_report} if planned_report else {}),
            **({"stockouts": stockout_report} if stockout_report else {}),
        },
        regions=regions,
        categories=categories,
        drivers=drivers,
        timings=timings,
    )


def _preferred_policy(
    validated: BacktestResult, challenger: BacktestResult, weights: dict[str, float]
) -> BacktestResult | None:
    ours = replace(validated, folds=list(validated.folds))
    theirs = replace(challenger, folds=list(challenger.folds))
    contest = select_model([ours, theirs], metric_weights=weights)
    if contest.winner is None or contest.winner.result is not theirs:
        return None
    return theirs


def _training_note(training: BacktestPlan, policies: list[str], size: int, start: int) -> str:
    learned = (
        f"It learns from the latest {size} periods, the same trailing window it was tested on"
        if start
        else "It learns from the full history, as it did when it was tested"
    )
    if len(policies) < 2:
        return f"{learned}."
    other = "all of the history" if training.scheme == "rolling" else "a trailing window"
    return f"{learned}; that tested at least as well as learning from {other}."


def _held_out(winner: BacktestResult) -> list[HeldOutPoint]:
    return [
        HeldOutPoint(horizon=step, actual=float(actual), predicted=float(predicted))
        for fold in winner.folds
        for step, actual, predicted in zip(fold.steps(), fold.y_true, fold.y_pred, strict=False)
        if np.isfinite(actual) and np.isfinite(predicted)
    ]


def _interval_check(
    winner: BacktestResult,
    plan: BacktestPlan,
    values: FloatArray,
    confidence_level: float,
    non_negative: bool,
    demand_class: str,
) -> dict[str, object]:
    folds = sorted(winner.folds, key=lambda fold: fold.fold)
    if not folds:
        return {"measured": False, "reason": "No held-out fold produced a comparable pair."}

    served: list[Interval] = []
    candidate: list[Interval] = []
    for index, fold in enumerate(folds):
        steps = fold.steps()
        earlier = BacktestResult(model=winner.model, folds=folds[:index])
        point = np.zeros(max(steps))
        point[np.asarray(steps) - 1] = fold.y_pred
        bands = build_intervals(
            point,
            earlier,
            confidence_level,
            history=values[: plan.cut_points[fold.fold]],
            non_negative=non_negative,
        )
        served.extend(
            Interval(
                horizon=step,
                actual=actual,
                lower=bands.lower[step - 1],
                upper=bands.upper[step - 1],
            )
            for step, actual in zip(steps, fold.y_true, strict=True)
        )

        seen = _held_out(earlier)
        if not seen:
            continue
        lower, upper = apply_halfwidths(
            fold.y_pred, steps, calibrate(seen, confidence_level).halfwidths
        )
        candidate.extend(
            Interval(
                horizon=step,
                actual=actual,
                lower=max(low, 0.0) if non_negative else low,
                upper=high,
            )
            for step, actual, low, high in zip(steps, fold.y_true, lower, upper, strict=True)
        )

    served_report = realised_coverage(served, confidence_level)
    served_pooled = _pooled(served, confidence_level)
    candidate_pooled = _pooled(candidate, confidence_level)

    return {
        "measured": True,
        "method": "calibrated_on_earlier_folds_only",
        "nominal": round(confidence_level, 4),
        "demand_class": demand_class,
        "served": served_report.as_dict(),
        "served_holds": served_report.holds,
        "served_worst_gap_pp": _finite_or_none(served_report.worst_gap_pp),
        **_pooled_fields("served", served_pooled),
        "candidate": realised_coverage(candidate, confidence_level).as_dict(),
        **_pooled_fields("candidate", candidate_pooled),
        "conformal_halfwidths": {
            str(step): round(width, 6)
            for step, width in sorted(
                calibrate(_held_out(winner), confidence_level).halfwidths.items()
            )
        },
        "sufficient_evidence": served_pooled is not None and served_pooled.measurable,
        "verdict": _interval_verdict(served_pooled, candidate_pooled),
    }


def _pooled(intervals: list[Interval], confidence_level: float) -> CoveragePoint | None:
    report = realised_coverage(
        (replace(one, horizon=1) for one in intervals),
        confidence_level,
    )
    return report.points[0] if report.points else None


def _pooled_fields(prefix: str, pooled: CoveragePoint | None) -> dict[str, object]:
    return {
        f"{prefix}_pooled": round(pooled.observed, 4) if pooled else None,
        f"{prefix}_pooled_observations": pooled.n_observations if pooled else 0,
        f"{prefix}_pooled_holds": bool(pooled and pooled.measurable and pooled.holds),
        f"{prefix}_pooled_gap_pp": _finite_or_none(pooled.gap_pp) if pooled else None,
        f"{prefix}_pooled_width": _finite_or_none(pooled.mean_width) if pooled else None,
    }


def _interval_verdict(served: CoveragePoint | None, candidate: CoveragePoint | None) -> str:
    if served is None or not served.measurable:
        return "insufficient_evidence"
    if served.holds:
        return "served_holds"
    if candidate is not None and candidate.measurable and candidate.holds:
        return "candidate_holds"
    return "neither_holds"


def _finite_or_none(value: float) -> float | None:
    return None if not np.isfinite(value) else round(float(value), 2)


def _value_add(results: list[BacktestResult], winner: BacktestResult) -> float:
    baselines = [
        result
        for result in results
        if result.model in BASELINE_MODELS and result is not winner and not result.failed
    ]
    if not baselines:
        return float("nan")

    for metric in ("wmape", "mase", "mae"):
        model_error = float(getattr(winner, metric, float("nan")))
        candidates = [float(getattr(base, metric, float("nan"))) for base in baselines]
        usable = [value for value in candidates if np.isfinite(value)]
        if np.isfinite(model_error) and usable:
            return forecast_value_add(model_error, min(usable))

    return float("nan")


RECENT_CHANGEPOINT_SHARE = 0.25


def _changepoint_note(changepoints: list[int], periods: list[date], n: int) -> str:
    latest = changepoints[-1]
    when = ", ".join(periods[index].isoformat() for index in changepoints[-3:])
    if latest >= n * (1.0 - RECENT_CHANGEPOINT_SHARE):
        return (
            f"The series changed level at {when}, with only {n - latest} period(s) since — "
            "the fit still carries the earlier regime, so treat the forecast as provisional "
            "until more of the new one has been recorded."
        )
    return f"The series changed level at {when}, which the fit spans."


def _fallback_reason(
    n_observations: int,
    floor: int,
    frequency: ForecastFrequency,
    n_folds: int,
    profile: SeriesProfile,
) -> str:
    season = (
        f"a {profile.seasonal_period}-period season was detected"
        if profile.has_seasonality
        else "no repeating season was detected"
    )
    return (
        f"Only {n_observations} periods of history at {frequency.value} frequency "
        f"({floor} needed for full model selection, and {season})"
        + (", and no validation fold could be built" if n_folds == 0 else "")
        + ". Fell back to a seasonal-naive baseline, or naive where a full "
        "season is unavailable."
    )


def _candidate_row(scored: ScoredCandidate) -> CandidateRow:
    result = scored.result
    return {
        "model": result.model.value,
        "rank": scored.rank,
        "selected": scored.selected,
        "mae": _finite(result.mae),
        "rmse": _finite(result.rmse),
        "smape": _finite(result.smape),
        "wmape": _finite(result.wmape),
        "mase": _finite(result.mase),
        "winkler": _finite(result.winkler),
        "score": _finite(scored.score),
        "folds": result.n_folds,
        "fit_seconds": round(result.fit_seconds, 4),
        "params": result.params,
        "failed": result.failed,
        "failure_reason": result.failure_reason,
        "folds_planned": result.folds_planned,
        "folds_failed": result.folds_failed,
        "folds_unconverged": result.folds_unconverged,
        "budget_seconds": result.budget_seconds,
        "stopped_by_budget": result.stopped_by_budget,
    }


def _serve_instead(selection: Selection, served: BacktestResult) -> None:
    for candidate in selection.candidates:
        candidate.selected = candidate.result is served
    chosen = next((candidate for candidate in selection.candidates if candidate.selected), None)
    if chosen is None:
        chosen = ScoredCandidate(
            result=served, score=float("inf"), rank=len(selection.candidates) + 1, selected=True
        )
        selection.candidates.append(chosen)
    selection.winner = chosen


def _validation_excluded(plan: BacktestPlan, censored: npt.NDArray[np.bool_]) -> int:
    scored = np.zeros(censored.size, dtype=bool)
    for cut in plan.cut_points:
        scored[cut : cut + plan.horizon] = True
    return int(np.sum(scored & censored))


def _fit_budget_report(
    results: list[BacktestResult], served: ModelKind, final_seconds: float
) -> dict[str, object]:
    allowance = None if served in BASELINE_MODELS else settings.forecast_candidate_budget_seconds
    return {
        "enforcement": "cooperative",
        "checked": (
            "before each candidate and each fold starts, between the alternatives a model "
            "tries inside one fit, and at every optimiser step of an ETS or SARIMAX fit; "
            "the final fit stops searching at its allowance but is never interrupted"
        ),
        "candidate_seconds": settings.forecast_candidate_budget_seconds,
        "run_seconds": settings.forecast_fit_budget_seconds,
        "exempt": sorted(kind.value for kind in BASELINE_MODELS),
        "stopped": [r.model.value for r in results if r.stopped_by_budget],
        "overran": {
            r.model.value: round(r.fit_seconds, 3)
            for r in results
            if r.budget_seconds is not None and r.fit_seconds > r.budget_seconds
        },
        "final_fit": {
            "model": served.value,
            "seconds": round(final_seconds, 3),
            "budget_seconds": allowance,
            "overran": allowance is not None and final_seconds > allowance,
        },
        "unconverged_folds": {
            r.model.value: r.folds_unconverged for r in results if r.folds_unconverged
        },
    }


def _baseline_kind(profile: SeriesProfile, size: int) -> ModelKind:
    seasonal = profile.seasonal_period > 1 and size >= profile.seasonal_period
    return ModelKind.SEASONAL_NAIVE if seasonal else ModelKind.NAIVE


def _finite(value: float) -> float | None:
    return float(value) if value is not None and np.isfinite(value) else None


def _in_sample_fit(
    values: FloatArray,
    model: Forecaster,
    kind: ModelKind,
    profile: SeriesProfile,
    start: int,
) -> list[float | None]:
    n = values.size
    fitted: list[float | None] = [None] * n

    if kind in (ModelKind.NAIVE, ModelKind.SEASONAL_NAIVE):
        period = profile.seasonal_period if kind is ModelKind.SEASONAL_NAIVE else 1
        period = max(1, min(period, n - 1))
        for index in range(period, n):
            fitted[index] = float(values[index - period])
        return fitted

    try:
        getter = getattr(model, "fitted_values", None)
        raw = (
            getter()
            if callable(getter)
            else getattr(getattr(model, "_fitted", None), "fittedvalues", None)
        )
        if raw is None:
            return fitted

        array = np.asarray(raw, dtype=float).ravel()
        for index in range(min(n - start, array.size)):
            if np.isfinite(array[index]):
                fitted[start + index] = float(array[index])
    except Exception:
        logger.debug("In-sample fit unavailable for %s", kind)

    return fitted


SEGMENT_CANDIDATES = (
    ModelKind.NAIVE,
    ModelKind.SEASONAL_NAIVE,
    ModelKind.THETA,
    ModelKind.HOLT_WINTERS,
    ModelKind.CROSTON,
)

LEAF_MODELS = (*SEGMENT_CANDIDATES, ModelKind.ETS)


@dataclass(slots=True)
class LeafSettings:
    candidates: tuple[ModelKind, ...] = SEGMENT_CANDIDATES
    metric_weights: dict[str, float] | None = None
    complexity_penalty_scale: float | None = None

    @classmethod
    def chosen(
        cls,
        candidate_models: list[str] | None,
        metric_weights: dict[str, float] | None,
        complexity_penalty_scale: float | None,
    ) -> LeafSettings:
        requested = {str(model).lower() for model in candidate_models or []}
        roster = tuple(kind for kind in LEAF_MODELS if kind.value in requested)
        return cls(
            candidates=roster or SEGMENT_CANDIDATES,
            metric_weights=dict(metric_weights) if metric_weights else None,
            complexity_penalty_scale=complexity_penalty_scale,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidates": [kind.value for kind in self.candidates],
            "metric_weights": self.metric_weights,
            "complexity_penalty_scale": self.complexity_penalty_scale,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any] | None) -> LeafSettings:
        if not payload:
            return cls()
        weights = payload.get("metric_weights")
        scale = payload.get("complexity_penalty_scale")
        return cls(
            candidates=tuple(ModelKind(kind) for kind in payload.get("candidates") or [])
            or SEGMENT_CANDIDATES,
            metric_weights={str(k): float(v) for k, v in weights.items()} if weights else None,
            complexity_penalty_scale=float(scale) if scale is not None else None,
        )


TOO_LITTLE_HISTORY = "Too little history to validate a model."
UNFILLED_GAPS = "This series has periods with no data, and the run was asked not to fill them."
NO_CANDIDATE_HELD_UP = "No candidate model survived backtesting."
FINAL_FIT_FAILED = "The winning model could not be fitted over the full history."


@dataclass(slots=True)
class LeafFit:
    label: str
    forecast: list[float] | None = None
    lower: list[float] | None = None
    upper: list[float] | None = None
    model: ModelKind | None = None
    wmape: float | None = None
    mase: float | None = None
    folds: int = 0
    blocked_reason: str | None = None
    selection: dict[str, Any] | None = None
    key: dict[str, str] = field(default_factory=dict)

    @property
    def fitted(self) -> bool:
        return self.forecast is not None

    @property
    def banded(self) -> bool:
        return self.lower is not None and self.upper is not None

    @property
    def accuracy(self) -> float | None:
        if self.wmape is None:
            return None
        value = accuracy_from_wmape(self.wmape)
        return round(float(value), 2) if np.isfinite(value) else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "forecast": self.forecast,
            "lower": self.lower,
            "upper": self.upper,
            "model": self.model.value if self.model else None,
            "wmape": self.wmape,
            "mase": self.mase,
            "folds": self.folds,
            "blocked_reason": self.blocked_reason,
            "selection": self.selection,
            "key": self.key,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> LeafFit:
        model = payload.get("model")
        wmape = payload.get("wmape")
        mase_value = payload.get("mase")

        def path(key: str) -> list[float] | None:
            value = payload.get(key)
            return [float(v) for v in value] if value is not None else None

        return cls(
            label=str(payload["label"]),
            forecast=path("forecast"),
            lower=path("lower"),
            upper=path("upper"),
            model=ModelKind(model) if model else None,
            wmape=float(wmape) if wmape is not None else None,
            mase=float(mase_value) if mase_value is not None else None,
            folds=int(payload.get("folds") or 0),
            blocked_reason=payload.get("blocked_reason"),
            selection=payload.get("selection"),
            key={str(name): str(value) for name, value in (payload.get("key") or {}).items()},
        )


def fit_leaf(
    label: str,
    periods: list[date],
    values: list[float],
    frequency: ForecastFrequency,
    horizon: int,
    max_folds: int | None,
    confidence_level: float,
    preparation: Preparation | None = None,
    settings: LeafSettings | None = None,
    stocked_out: list[bool] | None = None,
    key: dict[str, str] | None = None,
) -> LeafFit:
    try:
        fitted = _fit_leaf(
            label,
            periods,
            values,
            frequency,
            horizon,
            max_folds,
            confidence_level,
            preparation,
            settings or LeafSettings(),
            stocked_out,
        )
    except Exception as exc:
        logger.warning("Series %s failed to fit: %s", label, exc)
        fitted = LeafFit(label=label, blocked_reason=f"{type(exc).__name__}: {exc}")
    fitted.key = dict(key or {})
    return fitted


def _fit_leaf(
    label: str,
    periods: list[date],
    values: list[float],
    frequency: ForecastFrequency,
    horizon: int,
    max_folds: int | None,
    confidence_level: float,
    preparation: Preparation | None,
    settings: LeafSettings,
    stocked_out: list[bool] | None = None,
) -> LeafFit:
    prepare = preparation or Preparation()
    observed = np.asarray(values, dtype=float)
    censored = censored_mask(stocked_out, observed.size)
    history = prepare.apply(impute_censored(observed, censored))
    calendar = list(periods)

    if history.size < 2 or history.size != len(calendar) or not np.any(np.isfinite(history)):
        return LeafFit(label=label, blocked_reason=TOO_LITTLE_HISTORY)
    if not np.all(np.isfinite(history)):
        return LeafFit(label=label, blocked_reason=UNFILLED_GAPS)

    profile = profile_series(history, frequency)
    plan = plan_backtest(
        history.size,
        horizon,
        frequency,
        max_folds=max_folds,
        seasonal_period=profile.seasonal_period,
        mase_lag=profile.mase_lag,
    )
    if history.size < minimum_history(profile) or plan.n_folds == 0:
        return LeafFit(label=label, blocked_reason=TOO_LITTLE_HISTORY)

    results = [
        run_backtest(
            _make_factory(kind, frequency, None),
            kind,
            observed,
            calendar,
            plan,
            frequency,
            None,
            confidence_level,
            prepare=prepare,
            censored=censored,
        )
        for kind in settings.candidates
    ]

    weights = settings.metric_weights or metric_weights_for(profile.intermittent)
    selection = select_model(
        results,
        metric_weights=weights,
        n_observations=int(history.size),
        complexity_penalty_scale=settings.complexity_penalty_scale,
    )
    if selection.winner is None:
        return LeafFit(label=label, blocked_reason=NO_CANDIDATE_HELD_UP)

    kind = selection.winner.result.model
    start = training_start(plan, history.size)
    window = (
        prepare.apply(
            impute_censored(observed[start:], None if censored is None else censored[start:])
        )
        if start
        else history
    )
    try:
        model = _make_factory(kind, frequency, None)(window, calendar[start:])
        model.fit(window, calendar[start:])
        forecast = np.asarray(
            model.predict(horizon, future_periods(calendar[-1], horizon, frequency)),
            dtype=float,
        ).ravel()
    except Exception as exc:
        logger.debug("Series %s failed its final fit: %s", label, exc)
        return LeafFit(label=label, blocked_reason=f"{FINAL_FIT_FAILED} ({exc})")

    if forecast.size != horizon or not np.all(np.isfinite(forecast)):
        return LeafFit(label=label, blocked_reason=FINAL_FIT_FAILED)

    winning = selection.winner.result
    non_negative = nonnegative_target(history)
    if non_negative:
        forecast = np.maximum(forecast, 0.0)

    bands = build_intervals(
        forecast,
        winning,
        confidence_level,
        history=history,
        non_negative=non_negative,
    )

    return LeafFit(
        label=label,
        forecast=[float(v) for v in forecast],
        lower=[float(v) for v in bands.lower],
        upper=[float(v) for v in bands.upper],
        model=kind,
        wmape=float(winning.wmape) if np.isfinite(winning.wmape) else None,
        mase=float(winning.mase) if np.isfinite(winning.mase) else None,
        folds=winning.n_folds,
        selection={
            **settings.to_dict(),
            "metric_weights": weights,
            **({"stocked_out_periods": int(censored.sum())} if censored is not None else {}),
        },
    )


@dataclass(slots=True)
class SeriesResult:
    key: dict[str, str]
    label: str
    level: int
    path: tuple[str, ...]
    parent_path: tuple[str, ...] | None
    forecast: list[float]
    model: ModelKind | None
    wmape: float | None
    mase: float | None
    accuracy: float | None
    accuracy_measured: bool
    folds: int
    forecast_total: float
    lower: list[float]
    upper: list[float]
    history: list[float]
    current_total: float
    prior_total: float | None
    share: float | None
    status: SeriesStatus
    blocked_reason: str | None = None
    model_forecast_total: float | None = None
    selection: dict[str, Any] | None = None


def forecast_grouped(
    leaves: list[SegmentInput],
    group_by: list[str],
    total_path: FloatArray,
    frequency: ForecastFrequency,
    horizon: int,
    max_folds: int | None,
    confidence_level: float = 0.8,
    preparation: Preparation | None = None,
    aggregation: MeasureAggregation = MeasureAggregation.SUM,
) -> list[SeriesResult]:
    if not leaves:
        return []

    fits = [
        fit_leaf(
            leaf.label,
            leaf.periods,
            leaf.values,
            frequency,
            horizon,
            max_folds,
            confidence_level,
            preparation,
            stocked_out=leaf.stocked_out,
            key=leaf.key,
        )
        for leaf in leaves
    ]
    return assemble_grouped(leaves, fits, group_by, total_path, aggregation)


def _shares(leaves: list[SegmentInput], observations: list[float]) -> list[float] | None:
    weights = [
        abs(leaf.current_total) * expected
        for leaf, expected in zip(leaves, observations, strict=True)
    ]
    total = sum(weights)
    if total <= 0:
        return [1.0 / len(leaves)] * len(leaves) if leaves else None
    return [weight / total for weight in weights]


def _expected_observations(leaves: list[SegmentInput], averaged: bool) -> list[float]:
    if not averaged:
        return [1.0] * len(leaves)
    window = max((len(leaf.series) for leaf in leaves), default=0) or 1
    return [
        max(
            float(np.mean(leaf.counts[-window:])) if leaf.counts else 1.0, MIN_EXPECTED_OBSERVATIONS
        )
        for leaf in leaves
    ]


def assemble_grouped(
    leaves: list[SegmentInput],
    fits: list[LeafFit],
    group_by: list[str],
    total_path: FloatArray,
    aggregation: MeasureAggregation = MeasureAggregation.SUM,
) -> list[SeriesResult]:
    if not leaves:
        return []

    averaged = aggregation is MeasureAggregation.MEAN
    observations = _expected_observations(leaves, averaged)
    shares = _shares(leaves, observations)
    if shares is None:
        return []

    paths = [path_of(leaf.key, group_by) for leaf in leaves]
    by_share = dict(zip(paths, shares, strict=True))
    by_path = dict(zip(paths, leaves, strict=True))
    expected = dict(zip(paths, observations, strict=True))
    labelled = {leaf.label: path for leaf, path in zip(leaves, paths, strict=True)}

    def placed(fit: LeafFit) -> tuple[str, ...] | None:
        return path_of(fit.key, group_by) if fit.key else labelled.get(fit.label)

    fitted = {placed(fit): fit for fit in fits if fit.fitted}
    blocked = {placed(fit): fit.blocked_reason for fit in fits if not fit.fitted}

    total = np.asarray(total_path, dtype=float) * (sum(observations) if averaged else 1.0)
    root = build_tree(
        [
            (
                leaf.key,
                leaf.label,
                np.asarray(fitted[path].forecast, dtype=float) * expected[path]
                if path in fitted
                else total * by_share[path],
                by_share[path],
            )
            for leaf, path in zip(leaves, paths, strict=True)
        ],
        group_by,
    )
    reconcile_tree(root, total, non_negative=all_non_negative([leaf.values for leaf in leaves]))

    window = max((len(leaf.series) for leaf in leaves), default=0) or 1
    actuals = _roll_up_actuals(root, by_path, averaged=averaged, window=window)
    scales = _observations_below(root, expected) if averaged else {}
    total_sum = float(np.sum(total))
    results: list[SeriesResult] = []

    for node in walk(root):
        amount = node.reconciled if node.reconciled is not None else np.zeros(total.size)
        path = amount / scales[node.path] if averaged else amount
        value = float(np.sum(path))
        past = actuals[node.path]
        fit = fitted.get(node.path)

        results.append(
            SeriesResult(
                key=node.key,
                label=node.label,
                level=node.level,
                path=node.path,
                parent_path=None,
                forecast=[float(v) for v in path],
                lower=_rescale_band(fit.lower, fit.forecast, path) if fit and fit.banded else [],
                upper=_rescale_band(fit.upper, fit.forecast, path) if fit and fit.banded else [],
                model=fit.model if fit else None,
                wmape=fit.wmape if fit else None,
                mase=fit.mase if fit else None,
                accuracy=fit.accuracy if fit else None,
                accuracy_measured=fit is not None,
                folds=fit.folds if fit else 0,
                forecast_total=round(value, 4),
                history=[float(v) for v in past.history],
                current_total=round(past.current, 4),
                prior_total=round(past.prior, 4) if past.prior is not None else None,
                share=round(float(np.sum(amount)) / total_sum * 100.0, 2) if total_sum else None,
                status=(
                    SeriesStatus.ESTIMATED
                    if node.is_leaf and node.path in blocked
                    else SeriesStatus.FORECAST
                ),
                blocked_reason=blocked.get(node.path),
                model_forecast_total=round(float(sum(fit.forecast or ())), 4) if fit else None,
                selection=fit.selection if fit else None,
            )
        )

    _attach_parents(root, results)
    return results


@dataclass(slots=True)
class _Actuals:
    current: float
    prior: float | None
    history: FloatArray
    counts: FloatArray


MAX_RECONCILIATION_STRETCH = 2.0


def _rescale_band(
    bound: list[float] | None,
    fitted: list[float] | None,
    reconciled: FloatArray,
) -> list[float]:
    if bound is None or fitted is None:
        return []

    band = np.asarray(bound, dtype=float)
    point = np.asarray(fitted, dtype=float)
    target = np.asarray(reconciled, dtype=float)

    if band.size != point.size or point.size != target.size:
        return []

    reference = float(np.max(np.abs(point))) if point.size else 0.0
    if reference <= 0.0:
        return []

    own, coherent = float(np.sum(point)), float(np.sum(target))
    if own != 0.0:
        stretch = coherent / own
        if stretch <= 0.0 or stretch > MAX_RECONCILIATION_STRETCH:
            return []

    usable = np.abs(point) > reference * SCALABLE_FRACTION
    scale = np.where(usable, np.divide(target, np.where(usable, point, 1.0)), 1.0)
    offset = (band - point) * scale

    return [float(v) for v in target + offset]


def _observations_below(
    root: Node, expected: dict[tuple[str, ...], float]
) -> dict[tuple[str, ...], float]:
    below: dict[tuple[str, ...], float] = {}

    def visit(node: Node) -> float:
        count = (
            expected.get(node.path, MIN_EXPECTED_OBSERVATIONS)
            if node.is_leaf
            else sum(visit(child) for child in node.children)
        )
        below[node.path] = count
        return count

    visit(root)
    return below


def _roll_up_actuals(
    root: Node, leaves: dict[tuple[str, ...], SegmentInput], *, averaged: bool, window: int
) -> dict[tuple[str, ...], _Actuals]:
    totals: dict[tuple[str, ...], _Actuals] = {}

    def visit(node: Node) -> _Actuals:
        if node.is_leaf:
            leaf = leaves.get(node.path)
            if leaf is None:
                measured = _Actuals(0.0, None, np.zeros(0), np.zeros(0))
            else:
                history = np.asarray(leaf.values, dtype=float)
                counts = (
                    np.asarray(leaf.counts, dtype=float)
                    if len(leaf.counts) == history.size
                    else np.ones(history.size)
                )
                measured = _Actuals(leaf.current_total, leaf.prior_total, history, counts)
        else:
            parts = [visit(child) for child in node.children]
            measured = _averaged(parts, window) if averaged else _summed(parts)

        totals[node.path] = measured
        return measured

    visit(root)
    return totals


def _summed(parts: list[_Actuals]) -> _Actuals:
    priors = [part.prior for part in parts if part.prior is not None]
    return _Actuals(
        current=sum(part.current for part in parts),
        prior=sum(priors) if priors else None,
        history=_sum_histories([part.history for part in parts]),
        counts=_sum_histories([part.counts for part in parts]),
    )


def _averaged(parts: list[_Actuals], window: int) -> _Actuals:
    usable = [part for part in parts if part.history.size and part.counts.size]
    if not usable:
        return _Actuals(0.0, None, np.zeros(0), np.zeros(0))
    length = usable[0].history.size
    aligned = [
        part for part in usable if part.history.size == length and part.counts.size == length
    ]
    history, counts = weighted_means(
        [part.history for part in aligned], [part.counts for part in aligned]
    )
    has_prior = any(part.prior is not None for part in parts) and length > window
    return _Actuals(
        current=float(np.nansum(history[-window:])),
        prior=float(np.nansum(history[-2 * window : -window])) if has_prior else None,
        history=history,
        counts=counts,
    )


def _sum_histories(histories: list[FloatArray]) -> FloatArray:
    usable = [history for history in histories if history.size]
    if not usable:
        return np.zeros(0)

    length = usable[0].size
    aligned = [history for history in usable if history.size == length]
    if not aligned:
        return np.zeros(0)

    stacked = np.vstack(aligned)
    rolled = np.nansum(stacked, axis=0)
    return np.where(np.all(np.isnan(stacked), axis=0), np.nan, rolled)


def _attach_parents(root: Node, results: list[SeriesResult]) -> None:
    by_path = {result.path: result for result in results}

    def visit(node: Node, parent_path: tuple[str, ...] | None) -> None:
        row = by_path.get(node.path)
        if row is not None:
            row.parent_path = parent_path
        for child in node.children:
            visit(child, node.path)

    visit(root, None)


def _forecast_segments(
    segments: list[SegmentInput],
    total_path: FloatArray,
    winner: BacktestResult,
    frequency: ForecastFrequency,
    horizon: int,
    max_folds: int | None,
    confidence_level: float,
    preparation: Preparation | None = None,
    aggregation: MeasureAggregation = MeasureAggregation.SUM,
    settings: LeafSettings | None = None,
) -> list[SegmentOutput]:
    if not segments:
        return []

    averaged = aggregation is MeasureAggregation.MEAN
    observations = _expected_observations(segments, averaged)
    shares = _shares(segments, observations)
    if shares is None:
        return []

    total_amount = np.asarray(total_path, dtype=float) * (sum(observations) if averaged else 1.0)
    total_forecast = float(np.sum(total_amount))

    attempted = [
        fit_leaf(
            s.label,
            s.periods,
            s.values,
            frequency,
            horizon,
            max_folds,
            confidence_level,
            preparation,
            settings,
            s.stocked_out,
        )
        for s in segments
    ]
    fits = {fit.label: fit for fit in attempted if fit.fitted}

    paths = [
        np.asarray(fits[segment.label].forecast, dtype=float) * expected
        if segment.label in fits
        else total_amount * share
        for segment, share, expected in zip(segments, shares, observations, strict=True)
    ]
    reconciled = reconcile_to_total(
        paths,
        total_amount,
        shares,
        non_negative=all_non_negative([segment.values for segment in segments]),
    )

    if fits:
        gap = coherence_gap(
            [path for segment, path in zip(segments, paths, strict=True) if segment.label in fits],
            total_amount,
        )
        if gap > 0.25:
            logger.info(
                "Segment forecasts imply a total %.0f%% away from the direct one; "
                "reconciled toward the direct total.",
                gap * 100,
            )

    inherited = accuracy_from_wmape(winner.wmape)

    out: list[SegmentOutput] = []
    for segment, amount, expected in zip(segments, reconciled, observations, strict=True):
        path = amount / expected if averaged else amount
        change = None
        prior = segment.prior_total
        if prior:
            change = round((segment.current_total - prior) / abs(prior) * 100.0, 2)

        fit = fits.get(segment.label)
        if fit is not None:
            accuracy = fit.accuracy
        else:
            accuracy = round(float(inherited), 2) if np.isfinite(inherited) else None

        value = float(np.sum(path))
        out.append(
            SegmentOutput(
                label=segment.label,
                forecast_value=round(value, 4),
                prior_year_value=segment.prior_total,
                change_vs_last_year=change,
                accuracy=accuracy,
                share=(
                    round(float(np.sum(amount)) / total_forecast * 100.0, 2)
                    if total_forecast
                    else 0.0
                ),
                model=fit.model.value if fit and fit.model else None,
                accuracy_measured=fit is not None,
            )
        )

    out.sort(key=lambda s: s.forecast_value, reverse=True)
    return out


def _stability(series: list[float]) -> float:
    array = np.asarray(series, dtype=float)
    finite = array[np.isfinite(array)]
    if finite.size < 3:
        return float("nan")
    mean = float(np.mean(finite))
    std = float(np.std(finite))
    if mean == 0 or std == 0:
        return float("nan")
    return abs(mean) / std
