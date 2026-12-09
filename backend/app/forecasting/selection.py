from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field

from app.core.config import settings
from app.forecasting.backtest import MIN_FOLD_SHARE, BacktestResult, restrict_to
from app.models.enums import ModelKind

INTERMITTENT_METRIC_WEIGHTS: dict[str, float] = {
    "mae": 0.50,
    "rmse": 0.50,
}


def metric_weights_for(intermittent: bool) -> dict[str, float]:
    return dict(INTERMITTENT_METRIC_WEIGHTS if intermittent else settings.metric_weights)


METRIC_DISPLAY_NAMES: dict[str, str] = {
    "wmape": "wMAPE",
    "smape": "sMAPE",
    "rmse": "RMSE",
    "mae": "MAE",
    "winkler": "Winkler",
}


def metric_display_name(metric: str) -> str:
    return METRIC_DISPLAY_NAMES.get(metric.lower(), metric.upper())


def scoring_rule(
    weights: dict[str, float] | None = None, interval_weight: float | None = None
) -> str:
    weights = weights if weights is not None else settings.metric_weights
    interval = interval_weight if interval_weight is not None else settings.interval_weight
    return (
        "score = "
        + " + ".join(
            f"{weight:.2f}*norm({metric_display_name(metric)})"
            for metric, weight in weights.items()
        )
        + f" + {interval:.2f}*norm({metric_display_name('winkler')}) where measurable"
        + " + complexity_penalty; metrics min-max normalised across candidates, lower is better"
    )


COMPLEXITY_PENALTY: dict[ModelKind, float] = {
    ModelKind.NAIVE: 0.00,
    ModelKind.SEASONAL_NAIVE: 0.01,
    ModelKind.THETA: 0.015,
    ModelKind.CROSTON: 0.015,
    ModelKind.HOLT_WINTERS: 0.02,
    ModelKind.ETS: 0.02,
    ModelKind.ENSEMBLE: 0.025,
    ModelKind.SARIMAX: 0.03,
    ModelKind.PROPHET: 0.035,
    ModelKind.GRADIENT_BOOSTING: 0.04,
}

PARAMETER_BUDGET: dict[ModelKind, int] = {
    ModelKind.NAIVE: 1,
    ModelKind.SEASONAL_NAIVE: 2,
    ModelKind.THETA: 3,
    ModelKind.CROSTON: 2,
    ModelKind.HOLT_WINTERS: 6,
    ModelKind.ETS: 7,
    ModelKind.ENSEMBLE: 10,
    ModelKind.SARIMAX: 8,
    ModelKind.PROPHET: 12,
    ModelKind.GRADIENT_BOOSTING: 24,
}

MAX_PENALTY_SCALE = 3.0


def penalty_scale(n_observations: int | None, model: ModelKind) -> float:
    if not n_observations or n_observations <= 0:
        return 1.0

    budget = PARAMETER_BUDGET.get(model, 4)
    observations_per_parameter = n_observations / budget
    if observations_per_parameter >= 20:
        return 1.0
    return float(min(MAX_PENALTY_SCALE, 20.0 / max(observations_per_parameter, 1.0)))


@dataclass(slots=True)
class ScoredCandidate:
    result: BacktestResult
    score: float
    rank: int
    selected: bool = False


@dataclass(slots=True)
class Windows:
    evaluable: int = 0
    compared: int = 0

    @property
    def narrowed(self) -> bool:
        return self.compared < self.evaluable


@dataclass(slots=True)
class Selection:
    candidates: list[ScoredCandidate]
    winner: ScoredCandidate | None
    rationale: str
    scoring_rule: str = field(default_factory=scoring_rule)
    windows: Windows = field(default_factory=Windows)


def compare_on_common_windows(results: list[BacktestResult]) -> Windows:
    ran = [result for result in results if not result.failed and result.folds]
    evaluable: set[int] = set().union(*(result.windows for result in ran))
    if not evaluable:
        return Windows()

    floor = MIN_FOLD_SHARE * len(evaluable)
    common: set[int] | None = None
    for result in sorted(ran, key=lambda result: len(result.folds), reverse=True):
        shared = result.windows if common is None else common & result.windows
        if common is not None and len(shared) < floor:
            _set_aside(result, len(evaluable))
            continue
        common = shared

    compared = common or set()
    for result in ran:
        if not result.failed and result.windows != compared:
            restrict_to(result, compared)
    return Windows(evaluable=len(evaluable), compared=len(compared))


def _set_aside(result: BacktestResult, evaluable: int) -> None:
    own = f" ({result.failure_reason})" if result.failure_reason else ""
    result.failed = True
    result.failure_reason = (
        f"Forecast only {result.n_folds} of the {evaluable} validation windows the other "
        f"models forecast{own}, so it could not be compared with them on equal terms."
    )


OUTLIER_MAD_MULTIPLIER = 6.0


def _robust_ceiling(finite: list[float]) -> float:
    if len(finite) < 3:
        return max(finite)

    centre = statistics.median(finite)
    deviation = statistics.median([abs(value - centre) for value in finite])
    if deviation <= 0:
        return max(finite)
    return centre + OUTLIER_MAD_MULTIPLIER * deviation


def _normalise(values: list[float]) -> list[float]:
    finite = [v for v in values if math.isfinite(v)]
    if not finite:
        return [0.0] * len(values)

    ceiling = _robust_ceiling(finite)
    usable = [v for v in finite if v <= ceiling] or finite

    low, high = min(usable), max(usable)
    if math.isclose(low, high):
        return [0.0 if math.isfinite(v) and v <= high else 1.0 for v in values]

    span = high - low
    return [min(max((v - low) / span, 0.0), 1.0) if math.isfinite(v) else 1.0 for v in values]


def _scoreable(result: BacktestResult, weights: dict[str, float]) -> bool:
    return any(
        math.isfinite(float(getattr(result, metric, float("nan"))))
        for metric in weights
        if weights[metric] > 0.0
    )


def select_model(
    results: list[BacktestResult],
    metric_weights: dict[str, float] | None = None,
    complexity_penalties: dict[ModelKind, float] | None = None,
    n_observations: int | None = None,
    complexity_penalty_scale: float | None = None,
    windows: Windows | None = None,
) -> Selection:
    weights = metric_weights or settings.metric_weights
    penalties = complexity_penalties or COMPLEXITY_PENALTY
    penalty_multiplier = complexity_penalty_scale if complexity_penalty_scale is not None else 1.0
    interval_weight = settings.interval_weight

    rule_str = scoring_rule(weights, interval_weight)
    aligned = compare_on_common_windows(results)
    windows = Windows(
        evaluable=windows.evaluable if windows else aligned.evaluable,
        compared=aligned.compared,
    )

    usable = [r for r in results if not r.failed and _scoreable(r, weights)]

    if not usable:
        ran = [r for r in results if not r.failed]
        fallback = ran[0] if ran else (results[0] if results else None)
        unscored: list[ScoredCandidate] = [
            ScoredCandidate(result=r, score=float("inf"), rank=i + 1, selected=r is fallback)
            for i, r in enumerate(results)
        ]
        winner = next((c for c in unscored if c.selected), None)
        return Selection(
            candidates=unscored,
            winner=winner,
            rationale=(
                "No candidate produced a scoreable backtest; fell back to "
                f"{fallback.model.value if fallback else 'none'}."
            ),
            scoring_rule=rule_str,
            windows=windows,
        )

    normalised = {metric: _normalise([getattr(r, metric) for r in usable]) for metric in weights}

    interval_costs = [getattr(result, "winkler", float("nan")) for result in usable]
    comparable = sum(1 for cost in interval_costs if math.isfinite(cost))
    interval = _normalise(interval_costs) if comparable >= 2 else None

    scored: list[ScoredCandidate] = []
    for index, result in enumerate(usable):
        composite = sum(weight * normalised[metric][index] for metric, weight in weights.items())
        if interval is not None:
            composite += interval_weight * interval[index]
        composite += (
            penalties.get(result.model, 0.0)
            * penalty_scale(n_observations, result.model)
            * penalty_multiplier
        )
        scored.append(ScoredCandidate(result=result, score=composite, rank=0))

    scored.sort(key=lambda c: c.score)
    for position, candidate in enumerate(scored, start=1):
        candidate.rank = position
    scored[0].selected = True
    winner = scored[0]

    scored_ids = {id(c.result) for c in scored}
    failed = [r for r in results if id(r) not in scored_ids]
    for offset, result in enumerate(failed, start=len(scored) + 1):
        scored.append(ScoredCandidate(result=result, score=float("inf"), rank=offset))

    return Selection(
        candidates=scored,
        winner=winner,
        rationale=_rationale(winner, scored, windows),
        scoring_rule=rule_str,
        windows=windows,
    )


def _headline(result: BacktestResult) -> str:
    if math.isfinite(result.wmape):
        return f"off by {result.wmape:.1f}% on average"
    if math.isfinite(result.mae):
        return f"off by {result.mae:,.3g} on average"
    return "the only candidate that could be scored"


def _rationale(winner: ScoredCandidate, scored: list[ScoredCandidate], windows: Windows) -> str:
    name = winner.result.model.value.replace("_", " ").capitalize()
    folds = winner.result.n_folds
    parts = [
        f"{name} was {_headline(winner.result)} when tested against "
        f"{folds} stretch{'' if folds == 1 else 'es'} of history it had not seen."
    ]

    runner_up = next((c for c in scored[1:] if math.isfinite(c.score)), None)
    if runner_up is not None:
        runner_name = runner_up.result.model.value.replace("_", " ")
        if runner_up.score - winner.score < 0.05:
            winner_budget = PARAMETER_BUDGET.get(winner.result.model, 4)
            runner_budget = PARAMETER_BUDGET.get(runner_up.result.model, 4)
            if winner_budget < runner_budget:
                parts.append(
                    f"{runner_name.capitalize()} was so close behind that the simpler of "
                    "the two was preferred."
                )
            else:
                parts.append(f"{runner_name.capitalize()} was close behind.")
        else:
            parts.append(f"Next best was {runner_name}, off by {runner_up.result.wmape:.1f}%.")

    if windows.narrowed:
        parts.append(
            f"Every model was compared on the same {windows.compared} of {windows.evaluable} "
            "stretches, the ones they all managed to forecast."
        )

    skipped = [c for c in scored if c.result.failed]
    if skipped:
        names = ", ".join(c.result.model.value.replace("_", " ") for c in skipped)
        parts.append(
            f"{names[:1].upper()}{names[1:]} could not be tested on enough of the history, "
            f"so {'it was' if len(skipped) == 1 else 'they were'} left out."
        )

    return " ".join(parts)
