from __future__ import annotations

import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import numpy as np
import numpy.typing as npt

from app.core.config import settings
from app.forecasting.deadline import out_of_time

FloatArray = npt.NDArray[np.float64]

SEARCH_SEED = 20260804
MIN_EVALUATIONS = 4
ROWS_PER_EVALUATION = 12
CACHE_LIMIT = 64
SURVIVOR_SHARE = 1.0 / 3.0
MIN_SURVIVORS = 3
MAX_REFINEMENT_STEPS = 2
MIN_REFINEMENT = 4


def as_int(value: object, default: int = 0) -> int:
    return int(value) if isinstance(value, int | float | str) else default


def as_float(value: object, default: float = 0.0) -> float:
    return float(value) if isinstance(value, int | float | str) else default


@dataclass(slots=True)
class SearchSpace:
    choices: dict[str, Sequence[object]]

    def size(self) -> int:
        total = 1
        for values in self.choices.values():
            total *= max(len(values), 1)
        return total

    def sample(self, rng: np.random.Generator) -> dict[str, object]:
        return {key: values[rng.integers(len(values))] for key, values in self.choices.items()}

    def grid(self) -> list[dict[str, object]]:
        combinations: list[dict[str, object]] = [{}]
        for key, values in self.choices.items():
            combinations = [{**partial, key: value} for partial in combinations for value in values]
        return combinations

    def stratified(self, rng: np.random.Generator, count: int) -> list[dict[str, object]]:
        columns: dict[str, list[object]] = {}
        for key, values in self.choices.items():
            dealt: list[object] = []
            while len(dealt) < count:
                order = list(values)
                rng.shuffle(order)  # type: ignore[arg-type]
                dealt.extend(order)
            columns[key] = dealt[:count]

        seen: set[tuple] = set()
        sampled: list[dict[str, object]] = []
        for index in range(count):
            params = {key: column[index] for key, column in columns.items()}
            signature = tuple(sorted(params.items(), key=lambda item: item[0]))
            if signature in seen:
                continue
            seen.add(signature)
            sampled.append(params)
        return sampled


@dataclass(slots=True)
class TuningResult:
    params: dict[str, object]
    score: float
    evaluations: int
    method: str
    folds: int
    fits: int
    cap: int
    cut_short: bool = False

    def as_dict(self) -> dict[str, object]:
        return {
            "tuning_method": self.method,
            "tuning_evaluations": self.evaluations,
            "tuning_evaluation_cap": self.cap,
            "tuning_fits": self.fits,
            "tuning_folds": self.folds,
            "tuning_score": None if not np.isfinite(self.score) else round(self.score, 6),
            **({"search_cut_short": True} if self.cut_short else {}),
        }


@dataclass(slots=True)
class _Cache:
    entries: dict[str, TuningResult] = field(default_factory=dict)
    order: list[str] = field(default_factory=list)

    def get(self, key: str) -> TuningResult | None:
        return self.entries.get(key)

    def put(self, key: str, value: TuningResult) -> None:
        if key not in self.entries and len(self.order) >= CACHE_LIMIT:
            oldest = self.order.pop(0)
            self.entries.pop(oldest, None)
        if key not in self.entries:
            self.order.append(key)
        self.entries[key] = value


_CACHE = _Cache()


def evaluation_budget(n_rows: int, space_size: int) -> int:
    affordable = max(MIN_EVALUATIONS, n_rows // ROWS_PER_EVALUATION)
    return int(min(space_size, settings.tuning_max_evaluations, affordable))


def search_width(n_rows: int, space_size: int, folds: int) -> int:
    budget = evaluation_budget(n_rows, space_size)
    if folds < 2:
        return budget

    fits = budget * folds
    affordable = fits / (1.0 + folds * SURVIVOR_SHARE)
    return int(min(space_size, settings.tuning_max_evaluations, max(budget, round(affordable))))


def rows_to_validate() -> int:
    return settings.tuning_min_validation_rows * 3


def validation_splits(n_rows: int, horizon: int) -> list[tuple[int, int]]:
    min_rows = settings.tuning_min_validation_rows
    if n_rows < rows_to_validate():
        return []

    block = max(min_rows, min(horizon, n_rows // 5))
    folds = 1 if n_rows < 60 else 2 if n_rows < 200 else 3

    splits: list[tuple[int, int]] = []
    for index in range(folds):
        end = n_rows - index * block
        start = end - block
        if start < min_rows * 2:
            break
        splits.append((start, end))

    return list(reversed(splits))


def cache_key(
    name: str,
    matrix: FloatArray,
    target: FloatArray,
    space: SearchSpace,
    horizon: int,
    metric_weights: dict[str, float] | None = None,
    season: int = 1,
) -> str:
    digest = hashlib.blake2s(digest_size=16)
    digest.update(name.encode())
    digest.update(repr([(key, list(space.choices[key])) for key in sorted(space.choices)]).encode())
    digest.update(str(horizon).encode())
    digest.update(repr(sorted((metric_weights or {}).items())).encode())
    digest.update(str(season).encode())
    digest.update(repr(validation_splits(int(matrix.shape[0]), horizon)).encode())
    digest.update(str(settings.tuning_max_evaluations).encode())
    digest.update(np.asarray(matrix.shape, dtype=np.int64).tobytes())
    digest.update(np.ascontiguousarray(matrix, dtype=np.float64).tobytes())
    digest.update(np.ascontiguousarray(target, dtype=np.float64).tobytes())
    return digest.hexdigest()


def tuning_error(actual: FloatArray, predicted: FloatArray) -> float:
    denominator = float(np.sum(np.abs(actual)))
    if denominator <= 0.0:
        return float(np.mean(np.abs(actual - predicted)))
    return float(np.sum(np.abs(actual - predicted)) / denominator * 100.0)


def blended_error(
    actual: FloatArray,
    predicted: FloatArray,
    weights: dict[str, float] | None,
    insample: FloatArray | None = None,
    season: int = 1,
) -> float:
    if not weights:
        return tuning_error(actual, predicted)

    from app.forecasting.metrics import evaluate, mase

    scores = evaluate(actual, predicted)
    scale = float(np.mean(np.abs(actual)))
    if not np.isfinite(scale) or scale <= 0.0:
        scale = 1.0

    scaled_mae = scores["mae"] / scale * 100.0
    seasonal = (
        mase(actual, predicted, insample, max(1, season)) * 100.0
        if insample is not None and np.size(insample) > max(1, season)
        else float("nan")
    )

    comparable = {
        "wmape": scores["wmape"],
        "mase": seasonal if np.isfinite(seasonal) else scaled_mae,
        "rmse": scores["rmse"] / scale * 100.0,
        "mae": scaled_mae,
    }

    total = sum(weight for metric, weight in weights.items() if metric in comparable)
    if total <= 0.0:
        return tuning_error(actual, predicted)

    return (
        sum(
            weight * comparable[metric]
            for metric, weight in weights.items()
            if metric in comparable
        )
        / total
    )


FitPredict = Callable[[dict[str, object], int, int], FloatArray]


@dataclass(slots=True)
class _Search:
    target: FloatArray
    fit_predict: FitPredict
    metric_weights: dict[str, float] | None
    season: int
    fits: int = 0
    tried: set[tuple] = field(default_factory=set)
    fold_errors: dict[tuple, float] = field(default_factory=dict)

    def score(self, params: dict[str, object], folds: list[tuple[int, int]]) -> float:
        signature = _signature(params)
        self.tried.add(signature)
        errors: list[float] = []
        for start, end in folds:
            key = (signature, start, end)
            if key not in self.fold_errors:
                self.fold_errors[key] = self._fold_error(params, start, end)
            error = self.fold_errors[key]
            if not np.isfinite(error):
                return float("nan")
            errors.append(error)

        return float(np.mean(errors)) if errors else float("nan")

    def _fold_error(self, params: dict[str, object], start: int, end: int) -> float:
        self.fits += 1
        try:
            predictions = self.fit_predict(params, start, end)
        except Exception:
            return float("nan")

        actual = self.target[start:end]
        predictions = np.asarray(predictions, dtype=float).ravel()
        if predictions.size != actual.size or not np.all(np.isfinite(predictions)):
            return float("nan")
        return blended_error(
            actual, predictions, self.metric_weights, self.target[:start], self.season
        )


def tune(
    name: str,
    matrix: FloatArray,
    target: FloatArray,
    space: SearchSpace,
    fit_predict: FitPredict,
    horizon: int,
    metric_weights: dict[str, float] | None = None,
    season: int = 1,
) -> TuningResult:
    n_rows = int(matrix.shape[0])
    splits = validation_splits(n_rows, horizon)
    defaults = {key: values[len(values) // 2] for key, values in space.choices.items()}
    cap = settings.tuning_max_evaluations

    if not splits:
        return TuningResult(defaults, float("nan"), 0, "defaults_short_history", 0, 0, cap)

    key = cache_key(name, matrix, target, space, horizon, metric_weights, season)
    cached = _CACHE.get(key)
    if cached is not None:
        return cached

    width = search_width(n_rows, space.size(), len(splits))
    rng = np.random.default_rng(SEARCH_SEED)

    if space.size() <= width:
        candidates = space.grid()
        method = "grid"
    else:
        candidates = space.stratified(rng, width)
        method = "random"

    search = _Search(target, fit_predict, metric_weights, season)
    cut_short = False

    contenders = candidates
    screening_leader: tuple[dict[str, object], float] | None = None
    if len(splits) >= 2 and len(candidates) > MIN_SURVIVORS:
        screened: list[tuple[float, int]] = []
        for index, params in enumerate(candidates):
            if out_of_time() and any(np.isfinite(score) for score, _ in screened):
                cut_short = True
                break
            screened.append((search.score(params, splits[:1]), index))
        alive = sorted((score, index) for score, index in screened if np.isfinite(score))
        keep = max(MIN_SURVIVORS, int(len(candidates) * SURVIVOR_SHARE))
        contenders = [candidates[index] for _, index in alive[:keep]]
        method = f"{method}_halving"
        if alive:
            screening_leader = (candidates[alive[0][1]], alive[0][0])

    best_params, best_score = defaults, float("inf")

    for params in contenders:
        if out_of_time() and (np.isfinite(best_score) or screening_leader is not None):
            cut_short = True
            break
        score = search.score(params, splits)
        if np.isfinite(score) and score < best_score:
            best_params, best_score = params, score

    if cut_short and not np.isfinite(best_score) and screening_leader is not None:
        best_params, best_score = screening_leader

    if np.isfinite(best_score):
        if not cut_short:
            allowance = min(max(MIN_REFINEMENT, width // 2), cap - len(search.tried))
            best_params, best_score, refined = _refine(
                best_params, best_score, space, search.score, splits, allowance
            )
            if refined:
                method = f"{method}_refined"
            cut_short = out_of_time()
    else:
        method = "defaults_all_candidates_failed"

    result = TuningResult(
        best_params, best_score, len(search.tried), method, len(splits), search.fits, cap, cut_short
    )
    if not cut_short:
        _CACHE.put(key, result)
    return result


def _neighbours(space: SearchSpace, params: dict[str, object]) -> list[dict[str, object]]:
    around: list[dict[str, object]] = []
    for key, values in space.choices.items():
        ordered = list(values)
        try:
            at = ordered.index(params[key])
        except (KeyError, ValueError):
            continue
        for step in (-1, 1):
            index = at + step
            if 0 <= index < len(ordered):
                around.append({**params, key: ordered[index]})
    return around


def _refine(
    params: dict[str, object],
    score: float,
    space: SearchSpace,
    score_over: Callable[[dict[str, object], list[tuple[int, int]]], float],
    splits: list[tuple[int, int]],
    allowance: int,
) -> tuple[dict[str, object], float, int]:
    attempts = 0
    scored = 0
    visited = {_signature(params)}

    for _ in range(MAX_REFINEMENT_STEPS):
        improved = False
        for candidate in _neighbours(space, params):
            signature = _signature(candidate)
            if signature in visited:
                continue
            visited.add(signature)

            if attempts >= allowance or out_of_time():
                return params, score, scored
            attempts += 1

            trial = score_over(candidate, splits)
            if not np.isfinite(trial):
                continue
            scored += 1
            if trial < score:
                params, score, improved = candidate, trial, True
                break

        if not improved:
            break

    return params, score, scored


def _signature(params: dict[str, object]) -> tuple:
    return tuple(sorted(params.items(), key=lambda item: item[0]))
