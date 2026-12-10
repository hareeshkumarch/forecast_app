from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
import time
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl

from app.forecasting.diagnostics import profile_series
from app.forecasting.engine import ForecastInput, SeriesInput, run_forecast
from app.forecasting.frequency import (
    SEASONAL_PERIODS,
    add_periods,
    min_observations,
    period_start,
)
from app.forecasting.metrics import mase_scale
from app.models.enums import ForecastFrequency
from benchmarks.pooled import NAME as POOLED
from benchmarks.pooled import History, pooled_forecasts

PROTOCOL = "historical-v1"
CONFIDENCE_LEVEL = 0.8
DEFAULT_ORIGINS = 3
DEFAULT_MAX_FOLDS = 3
DEFAULT_CHALLENGERS = ("theta", "ets")
BASELINES = ("last_value", "seasonal_repeat")
INCUMBENT = "incumbent"
WMAPE_DEMAND = frozenset({"smooth", "erratic"})
SPARSE_DEMAND = frozenset({"intermittent", "lumpy"})

HORIZONS = {
    ForecastFrequency.DAILY: 28,
    ForecastFrequency.WEEKLY: 13,
    ForecastFrequency.MONTHLY: 12,
    ForecastFrequency.QUARTERLY: 4,
}

MACRO_SERIES = ("realgdp", "realcons", "realinv", "realgovt", "realdpi", "cpi", "m1", "unemp")
PANEL_SEED = 20261209
PANEL_MONTHS = 96
PANEL_START = date(2017, 1, 1)
PANEL_SERIES = (("dense", 12), ("sparse", 8), ("short", 8))

MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


@dataclass(slots=True, frozen=True)
class Series:
    key: str
    frequency: ForecastFrequency
    periods: tuple[date, ...]
    values: tuple[float, ...]


@dataclass(slots=True, frozen=True)
class Corpus:
    name: str
    note: str
    series: tuple[Series, ...]

    @property
    def digest(self) -> str:
        content = [
            [s.key, s.frequency.value, [p.isoformat() for p in s.periods], list(s.values)]
            for s in self.series
        ]
        return hashlib.sha256(json.dumps(content, sort_keys=True).encode("utf-8")).hexdigest()


@dataclass(slots=True, frozen=True)
class Cutoff:
    series: str
    observations: int
    train_through: date
    holdout: bool


@dataclass(slots=True, frozen=True)
class Method:
    name: str
    candidate_models: tuple[str, ...] | None = None
    baseline: str | None = None
    shared: bool = False


@dataclass(slots=True)
class Forecast:
    method: str
    series: str
    demand: str
    history: str
    holdout: bool
    actual: np.ndarray
    scale: float
    predicted: np.ndarray | None = None
    lower: np.ndarray | None = None
    upper: np.ndarray | None = None
    seconds: float | None = None


@dataclass(slots=True)
class Row:
    method: str
    step: int | None
    demand: str
    history: str
    planned: int
    evaluated: int
    bias_pct: float | None
    scaled_error: float | None
    wmape_pct: float | None
    interval_coverage_pct: float | None
    fit_seconds: float | None

    @property
    def evaluation_coverage_pct(self) -> float:
        return 100.0 * self.evaluated / self.planned if self.planned else 0.0

    def as_dict(self) -> dict[str, object]:
        return {
            "method": self.method,
            "step": self.step,
            "demand": self.demand,
            "history": self.history,
            "planned": self.planned,
            "evaluated": self.evaluated,
            "evaluation_coverage_pct": round(self.evaluation_coverage_pct, 2),
            "bias_pct": _rounded(self.bias_pct),
            "scaled_error": _rounded(self.scaled_error),
            "wmape_pct": _rounded(self.wmape_pct),
            "interval_coverage_pct": _rounded(self.interval_coverage_pct),
            "fit_seconds": _rounded(self.fit_seconds),
        }


@dataclass(slots=True)
class Evaluation:
    corpus: Corpus
    origins: int
    methods: list[Method]
    cutoffs: list[Cutoff] = field(default_factory=list)
    demand: dict[str, str] = field(default_factory=dict)
    history: dict[str, str] = field(default_factory=dict)
    forecasts: list[Forecast] = field(default_factory=list)
    failures: dict[str, int] = field(default_factory=lambda: defaultdict(int))


def public_corpus() -> Corpus:
    import statsmodels.datasets as bundled

    series: list[Series] = []
    macro = bundled.macrodata.load_pandas().data
    quarters = tuple(
        date(int(year), (int(quarter) - 1) * 3 + 1, 1)
        for year, quarter in zip(macro["year"], macro["quarter"], strict=True)
    )
    for column in MACRO_SERIES:
        series.append(
            Series(
                key=f"us-macro/{column}",
                frequency=ForecastFrequency.QUARTERLY,
                periods=quarters,
                values=tuple(float(value) for value in macro[column]),
            )
        )

    weekly = bundled.co2.load_pandas().data.dropna()
    monthly = weekly.groupby([weekly.index.year, weekly.index.month])["co2"].mean()
    series.append(
        Series(
            key="mauna-loa/co2",
            frequency=ForecastFrequency.MONTHLY,
            periods=tuple(date(int(year), int(month), 1) for year, month in monthly.index),
            values=tuple(float(value) for value in monthly),
        )
    )

    elnino = bundled.elnino.load_pandas().data
    periods: list[date] = []
    values: list[float] = []
    for _, row in elnino.iterrows():
        for month, column in enumerate(MONTHS, start=1):
            periods.append(date(int(row["YEAR"]), month, 1))
            values.append(float(row[column]))
    series.append(
        Series(
            key="noaa/elnino-sea-temperature",
            frequency=ForecastFrequency.MONTHLY,
            periods=tuple(periods),
            values=tuple(values),
        )
    )

    return Corpus(
        name="public",
        note=(
            "Recorded public-domain series shipped with statsmodels: US quarterly macro "
            "aggregates, Mauna Loa CO2 by month and El Nino sea temperature by month. None "
            "of them was used to tune the engine."
        ),
        series=tuple(series),
    )


def panel_corpus() -> Corpus:
    rng = np.random.default_rng(PANEL_SEED)
    t = np.arange(PANEL_MONTHS, dtype=float)
    months = t % 12
    shape = (
        0.2 * np.sin(2 * np.pi * (months - 3) / 12) + 0.15 * (months == 10) + 0.35 * (months == 11)
    )
    periods = tuple(
        add_periods(PANEL_START, index, ForecastFrequency.MONTHLY) for index in range(PANEL_MONTHS)
    )
    series: list[Series] = []
    for kind, count in PANEL_SERIES:
        for index in range(count):
            path = np.exp(rng.normal(0.003, 0.004) * t) * (1 + rng.uniform(0.6, 1.4) * shape)
            if kind == "sparse":
                values = rng.poisson(rng.uniform(0.15, 1.2) * path).astype(float)
            else:
                level = float(np.exp(rng.normal(6.0, 0.7)))
                noise = rng.normal(0.0, rng.uniform(0.05, 0.12), PANEL_MONTHS)
                values = np.maximum(level * path * (1 + noise), 0.0)
            kept = int(rng.integers(24, 31)) if kind == "short" else PANEL_MONTHS
            series.append(
                Series(
                    key=f"panel/{kind}-{index + 1:02d}",
                    frequency=ForecastFrequency.MONTHLY,
                    periods=periods[-kept:],
                    values=tuple(float(value) for value in values[-kept:]),
                )
            )
    return Corpus(
        name="panel",
        note=(
            f"Synthetic, seed {PANEL_SEED}: {PANEL_MONTHS} months of related series that share "
            "one seasonal shape with their own level, growth and noise. Twelve are dense, eight "
            "are sparse counts and eight were launched within the last 24 to 30 months. It "
            "shows what pooling can learn where series really are related; your own history "
            "is the evidence that counts."
        ),
        series=tuple(series),
    )


def file_corpus(
    path: Path,
    *,
    time_column: str,
    value_column: str,
    series_columns: Sequence[str],
    frequency: ForecastFrequency,
) -> Corpus:
    frame = pl.read_parquet(path) if path.suffix == ".parquet" else pl.read_csv(path)
    frame = frame.select(
        pl.col(time_column).cast(pl.Utf8).str.to_date(strict=False).alias("_period"),
        pl.col(value_column).cast(pl.Float64, strict=False).alias("_value"),
        *[pl.col(column).cast(pl.Utf8).fill_null("") for column in series_columns],
    ).drop_nulls(["_period"])

    grouped: dict[str, dict[date, float]] = defaultdict(lambda: defaultdict(float))
    for row in frame.iter_rows(named=True):
        key = "/".join(str(row[column]) for column in series_columns) or value_column
        grouped[key][period_start(row["_period"], frequency)] += row["_value"] or 0.0

    series: list[Series] = []
    for key in sorted(grouped):
        totals = grouped[key]
        calendar = [min(totals)]
        while calendar[-1] < max(totals):
            calendar.append(add_periods(calendar[-1], 1, frequency))
        series.append(
            Series(
                key=key,
                frequency=frequency,
                periods=tuple(calendar),
                values=tuple(totals.get(period, 0.0) for period in calendar),
            )
        )
    return Corpus(
        name=path.name,
        note=(
            f"{value_column} by {', '.join(series_columns) or 'total'} from {path.name}, summed "
            f"per {frequency.value} period; a period with no rows counts as zero."
        ),
        series=tuple(series),
    )


def horizon_for(series: Series, override: int | None = None) -> int:
    return override or HORIZONS[series.frequency]


def cutoffs_for(series: Series, horizon: int, origins: int) -> list[Cutoff]:
    outer = len(series.values) - horizon
    floor = max(min_observations(series.frequency), horizon)
    if outer < floor:
        return []
    rolling = [outer - k * horizon for k in range(origins, 0, -1) if outer - k * horizon >= floor]
    return [
        Cutoff(
            series=series.key,
            observations=index,
            train_through=series.periods[index - 1],
            holdout=index == outer,
        )
        for index in [*rolling, outer]
    ]


def history_class(observations: int, demand: str, frequency: ForecastFrequency) -> str:
    if observations < 2 * SEASONAL_PERIODS[frequency]:
        return "short"
    return "sparse" if demand in SPARSE_DEMAND else "dense"


def default_methods(
    challengers: Iterable[str] = DEFAULT_CHALLENGERS, *, pooled: bool = False
) -> list[Method]:
    return [
        Method(INCUMBENT),
        *[Method(name, candidate_models=(name,)) for name in challengers],
        *([Method(POOLED, shared=True)] if pooled else []),
        *[Method(name, baseline=name) for name in BASELINES],
    ]


def last_value(train: np.ndarray, horizon: int) -> np.ndarray:
    return np.full(horizon, float(train[-1]))


def seasonal_repeat(train: np.ndarray, horizon: int, period: int) -> np.ndarray | None:
    if train.size < period:
        return None
    season = train[-period:]
    return np.asarray([season[step % period] for step in range(horizon)], dtype=float)


def evaluate(
    corpus: Corpus,
    *,
    methods: list[Method],
    origins: int = DEFAULT_ORIGINS,
    horizon: int | None = None,
    max_folds: int = DEFAULT_MAX_FOLDS,
    progress: bool = False,
) -> Evaluation:
    evaluation = Evaluation(corpus=corpus, origins=origins, methods=methods)
    shared: dict[tuple[ForecastFrequency, date, int], tuple[dict[str, np.ndarray], float]] = {}
    for series in corpus.series:
        steps = horizon_for(series, horizon)
        values = np.asarray(series.values, dtype=float)
        planned = cutoffs_for(series, steps, origins)
        if not planned:
            continue
        evaluation.cutoffs.extend(planned)
        demand = profile_series(values[: planned[-1].observations], series.frequency).demand_class
        evaluation.demand[series.key] = demand
        history = history_class(planned[-1].observations, demand, series.frequency)
        evaluation.history[series.key] = history
        period = SEASONAL_PERIODS[series.frequency]

        for cutoff in planned:
            train = values[: cutoff.observations]
            actual = values[cutoff.observations : cutoff.observations + steps]
            scale = mase_scale(train, period)
            for method in methods:
                forecast = Forecast(
                    method=method.name,
                    series=series.key,
                    demand=demand,
                    history=history,
                    holdout=cutoff.holdout,
                    actual=actual,
                    scale=scale,
                )
                if method.baseline == "last_value":
                    forecast.predicted = last_value(train, steps)
                elif method.baseline == "seasonal_repeat":
                    forecast.predicted = seasonal_repeat(train, steps, period)
                elif method.shared:
                    _shared(forecast, method, corpus, series, cutoff, steps, shared, evaluation)
                else:
                    _engine(forecast, method, series, cutoff, train, steps, max_folds, evaluation)
                evaluation.forecasts.append(forecast)
            if progress:
                print(
                    f"  {series.key} through {cutoff.train_through.isoformat()}"
                    f"{' (outer holdout)' if cutoff.holdout else ''}",
                    file=sys.stderr,
                )
    return evaluation


def _engine(
    forecast: Forecast,
    method: Method,
    series: Series,
    cutoff: Cutoff,
    train: np.ndarray,
    steps: int,
    max_folds: int,
    evaluation: Evaluation,
) -> None:
    started = time.perf_counter()
    try:
        result = run_forecast(
            ForecastInput(
                series=SeriesInput(
                    periods=list(series.periods[: cutoff.observations]), values=train.tolist()
                ),
                frequency=series.frequency,
                horizon=steps,
                confidence_level=CONFIDENCE_LEVEL,
                max_folds=max_folds,
                model_options=(
                    {"candidate_models": list(method.candidate_models)}
                    if method.candidate_models
                    else None
                ),
            )
        )
    except Exception:
        evaluation.failures[method.name] += 1
        return
    forecast.seconds = time.perf_counter() - started
    forecast.predicted = np.asarray(result.point_forecast[:steps], dtype=float)
    forecast.lower = np.asarray(result.lower_bound[:steps], dtype=float)
    forecast.upper = np.asarray(result.upper_bound[:steps], dtype=float)


def _shared(
    forecast: Forecast,
    method: Method,
    corpus: Corpus,
    series: Series,
    cutoff: Cutoff,
    steps: int,
    fits: dict[tuple[ForecastFrequency, date, int], tuple[dict[str, np.ndarray], float]],
    evaluation: Evaluation,
) -> None:
    key = (series.frequency, cutoff.train_through, steps)
    if key not in fits:
        started = time.perf_counter()
        histories = [
            History(other.key, other.periods[:seen], np.asarray(other.values[:seen], dtype=float))
            for other in corpus.series
            if other.frequency is series.frequency
            and (seen := bisect_right(other.periods, cutoff.train_through)) >= 2
        ]
        try:
            predicted = pooled_forecasts(histories, series.frequency, steps)
        except Exception:
            predicted = {}
        fits[key] = (predicted, (time.perf_counter() - started) / max(1, len(histories)))
    predicted, seconds = fits[key]
    if series.key not in predicted:
        evaluation.failures[method.name] += 1
        return
    forecast.predicted = predicted[series.key]
    forecast.seconds = seconds


def summarise(
    forecasts: Iterable[Forecast],
    method: str,
    *,
    step: int | None = None,
    demand: str = "all",
    history: str = "all",
) -> Row:
    chosen = [
        forecast
        for forecast in forecasts
        if forecast.method == method
        and (demand == "all" or forecast.demand == demand)
        and (history == "all" or forecast.history == history)
    ]
    planned = evaluated = 0
    errors: list[float] = []
    actuals: list[float] = []
    scaled: list[float] = []
    weighted_error = weighted_actual = 0.0
    inside = bounded = 0
    seconds = [forecast.seconds for forecast in chosen if forecast.seconds is not None]

    for forecast in chosen:
        positions = range(forecast.actual.size) if step is None else [step - 1]
        for index in positions:
            if index >= forecast.actual.size:
                continue
            planned += 1
            if forecast.predicted is None or not np.isfinite(forecast.predicted[index]):
                continue
            evaluated += 1
            actual = float(forecast.actual[index])
            error = float(forecast.predicted[index]) - actual
            errors.append(error)
            actuals.append(actual)
            if np.isfinite(forecast.scale) and forecast.scale > 0:
                scaled.append(abs(error) / forecast.scale)
            if forecast.demand in WMAPE_DEMAND:
                weighted_error += abs(error)
                weighted_actual += abs(actual)
            if forecast.lower is not None and forecast.upper is not None:
                bounded += 1
                inside += int(forecast.lower[index] <= actual <= forecast.upper[index])

    volume = float(np.sum(np.abs(actuals))) if actuals else 0.0
    return Row(
        method=method,
        step=step,
        demand=demand,
        history=history,
        planned=planned,
        evaluated=evaluated,
        bias_pct=float(np.sum(errors)) / volume * 100.0 if volume else None,
        scaled_error=float(np.mean(scaled)) if scaled else None,
        wmape_pct=weighted_error / weighted_actual * 100.0 if weighted_actual else None,
        interval_coverage_pct=100.0 * inside / bounded if bounded else None,
        fit_seconds=float(np.mean(seconds)) if seconds else None,
    )


def section(evaluation: Evaluation, *, holdout: bool) -> dict[str, list[dict[str, object]]]:
    forecasts = [forecast for forecast in evaluation.forecasts if forecast.holdout is holdout]
    names = [method.name for method in evaluation.methods]
    longest = max((forecast.actual.size for forecast in forecasts), default=0)
    demands = sorted({forecast.demand for forecast in forecasts})
    histories = sorted({forecast.history for forecast in forecasts})
    return {
        "overall": [summarise(forecasts, name).as_dict() for name in names],
        "by_horizon": [
            summarise(forecasts, name, step=step).as_dict()
            for step in range(1, longest + 1)
            for name in names
        ],
        "by_demand": [
            summarise(forecasts, name, demand=demand).as_dict()
            for demand in demands
            for name in names
        ],
        "by_history": [
            summarise(forecasts, name, history=history).as_dict()
            for history in histories
            for name in names
        ],
    }


def report(evaluation: Evaluation, *, horizon: int | None, max_folds: int) -> dict[str, object]:
    holdout = section(evaluation, holdout=True)
    return {
        "protocol": PROTOCOL,
        "corpus": {
            "name": evaluation.corpus.name,
            "digest": evaluation.corpus.digest,
            "note": evaluation.corpus.note,
            "series": len(evaluation.demand),
        },
        "settings": {
            "origins": evaluation.origins,
            "horizon": horizon,
            "max_folds": max_folds,
            "confidence_level": CONFIDENCE_LEVEL,
        },
        "methods": [method.name for method in evaluation.methods],
        "demand": dict(sorted(evaluation.demand.items())),
        "history": dict(sorted(evaluation.history.items())),
        "cutoffs": [
            {
                "series": cutoff.series,
                "observations": cutoff.observations,
                "train_through": cutoff.train_through.isoformat(),
                "holdout": cutoff.holdout,
            }
            for cutoff in evaluation.cutoffs
        ],
        "failures": dict(evaluation.failures),
        "rolling": section(evaluation, holdout=False),
        "holdout": holdout,
        "verdict": verdict(holdout["overall"]),
    }


def verdict(overall: list[dict[str, object]]) -> dict[str, object]:
    errors = {str(row["method"]): row["scaled_error"] for row in overall}
    incumbent = errors.get(INCUMBENT)
    baselines = {
        name: value
        for name, value in errors.items()
        if name in BASELINES and isinstance(value, float)
    }
    if not isinstance(incumbent, float) or not baselines:
        return {"skill_vs_best_baseline": None, "best_baseline": None, "skill_vs_incumbent": {}}
    best = min(baselines, key=lambda name: baselines[name])
    return {
        "best_baseline": best,
        "skill_vs_best_baseline": round(1.0 - incumbent / baselines[best], 4),
        "skill_vs_incumbent": {
            name: round(1.0 - value / incumbent, 4)
            for name, value in errors.items()
            if name != INCUMBENT and isinstance(value, float) and incumbent > 0
        },
    }


def compare(current: dict[str, object], previous: dict[str, object]) -> list[str]:
    if previous.get("protocol") != current.get("protocol"):
        raise SystemExit("The earlier report used another protocol; their numbers do not compare.")
    old_corpus, new_corpus = previous.get("corpus"), current.get("corpus")
    if not isinstance(old_corpus, dict) or not isinstance(new_corpus, dict):
        raise SystemExit("A report has no corpus section.")
    if old_corpus.get("digest") != new_corpus.get("digest"):
        raise SystemExit("The earlier report was run on other data; their numbers do not compare.")
    if previous.get("settings") != current.get("settings"):
        raise SystemExit("The earlier report used other settings; their numbers do not compare.")

    def holdout_errors(report_: dict[str, object]) -> dict[str, float | None]:
        held = report_["holdout"]
        assert isinstance(held, dict)
        return {str(row["method"]): row["scaled_error"] for row in held["overall"]}

    before, after = holdout_errors(previous), holdout_errors(current)
    lines = ["", "outer holdout scaled error against the earlier report"]
    for method, value in after.items():
        earlier = before.get(method)
        if isinstance(value, float) and isinstance(earlier, float):
            lines.append(f"  {method:18} {earlier:8.3f} -> {value:8.3f}  ({value - earlier:+.3f})")
        else:
            lines.append(f"  {method:18} {'—':>8} -> {_cell(value, 3):>8}")
    return lines


def render(report_: dict[str, object]) -> str:
    corpus = report_["corpus"]
    settings = report_["settings"]
    assert isinstance(corpus, dict) and isinstance(settings, dict)
    lines = [
        f"protocol {report_['protocol']}   corpus {corpus['name']} "
        f"({corpus['series']} series, {str(corpus['digest'])[:12]})",
        str(corpus["note"]),
        f"{settings['origins']} rolling origin(s) before an outer holdout; "
        f"engine backtests at most {settings['max_folds']} fold(s) per fit",
    ]
    for name, title in (("rolling", "rolling cutoffs"), ("holdout", "outer holdout")):
        block = report_[name]
        assert isinstance(block, dict)
        lines += ["", title.upper(), _table(block["overall"], "method")]
        lines += ["", f"{title}: scaled error by step", _by_step(block["by_horizon"])]
        lines += ["", f"{title}: by demand type", _table(block["by_demand"], "demand")]
        lines += ["", f"{title}: by history", _table(block["by_history"], "history")]
    verdict_ = report_["verdict"]
    assert isinstance(verdict_, dict)
    if verdict_.get("best_baseline"):
        lines += [
            "",
            f"outer holdout skill of the incumbent against {verdict_['best_baseline']}: "
            f"{float(verdict_['skill_vs_best_baseline']) * 100:+.1f}% "
            "(positive means a smaller scaled error)",
        ]
        for name, skill in dict(verdict_.get("skill_vs_incumbent") or {}).items():
            lines.append(f"  {name:18} against the incumbent: {float(skill) * 100:+.1f}%")
    return "\n".join(lines)


def _table(rows: list[dict[str, object]], lead: str) -> str:
    segmented = lead in ("demand", "history")
    header = (
        f"{lead if segmented else '':10} {'method':18} {'evaluated':>11} "
        f"{'bias %':>8} {'scaled':>8} {'wMAPE %':>8} {'cover %':>8} {'fit s':>7}"
    )
    lines = [header]
    for row in rows:
        lines.append(
            f"{str(row[lead]) if segmented else '':10} {row['method']!s:18} "
            f"{row['evaluated']:>5}/{row['planned']:<5} "
            f"{_cell(row['bias_pct'], 2):>8} {_cell(row['scaled_error'], 3):>8} "
            f"{_cell(row['wmape_pct'], 2):>8} {_cell(row['interval_coverage_pct'], 1):>8} "
            f"{_cell(row['fit_seconds'], 2):>7}"
        )
    return "\n".join(lines)


def _by_step(rows: list[dict[str, object]]) -> str:
    methods = list(dict.fromkeys(str(row["method"]) for row in rows))
    steps = sorted({int(str(row["step"])) for row in rows})
    lines = [f"{'step':>4} " + " ".join(f"{method[:14]:>14}" for method in methods)]
    lookup = {(row["method"], row["step"]): row["scaled_error"] for row in rows}
    for step in steps:
        lines.append(
            f"{step:>4} "
            + " ".join(f"{_cell(lookup.get((method, step)), 3):>14}" for method in methods)
        )
    return "\n".join(lines)


def _cell(value: object, digits: int) -> str:
    return f"{value:.{digits}f}" if isinstance(value, float) else "—"


def _rounded(value: float | None) -> float | None:
    return None if value is None or not np.isfinite(value) else round(value, 4)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Benchmark the forecasting pipeline on recorded history. Each series is cut at "
            "rolling origins, and its last horizon is held out for one final evaluation that "
            "nothing earlier saw. The incumbent (full model selection), forced challengers and "
            "the last-value and seasonal-repeat baselines are scored at the same cutoffs."
        )
    )
    parser.add_argument(
        "--corpus",
        default="public",
        help="public, panel, or the path of a CSV or Parquet of your own history",
    )
    parser.add_argument("--time", default="date", help="time column of --corpus")
    parser.add_argument("--value", default="value", help="value column of --corpus")
    parser.add_argument("--series", default="", help="comma-separated series key columns")
    parser.add_argument(
        "--frequency",
        default=ForecastFrequency.MONTHLY.value,
        choices=[frequency.value for frequency in ForecastFrequency],
    )
    parser.add_argument("--horizon", type=int, help="periods ahead (default by frequency)")
    parser.add_argument("--origins", type=int, default=DEFAULT_ORIGINS)
    parser.add_argument("--max-folds", type=int, default=DEFAULT_MAX_FOLDS)
    parser.add_argument(
        "--challengers",
        default=",".join(DEFAULT_CHALLENGERS),
        help="comma-separated models to force one at a time",
    )
    parser.add_argument(
        "--pooled",
        action="store_true",
        help="add one boosting model trained across every series of a frequency",
    )
    parser.add_argument("--against", type=Path, help="an earlier --json report to compare with")
    parser.add_argument("--json", action="store_true", help="emit the report as JSON")
    args = parser.parse_args()
    for handler in logging.getLogger().handlers:
        if isinstance(handler, logging.StreamHandler):
            handler.setStream(sys.stderr)

    corpus = (
        public_corpus()
        if args.corpus == "public"
        else panel_corpus()
        if args.corpus == "panel"
        else file_corpus(
            Path(args.corpus),
            time_column=args.time,
            value_column=args.value,
            series_columns=[column for column in args.series.split(",") if column],
            frequency=ForecastFrequency(args.frequency),
        )
    )
    methods = default_methods(
        (name for name in args.challengers.split(",") if name), pooled=args.pooled
    )
    evaluation = evaluate(
        corpus,
        methods=methods,
        origins=args.origins,
        horizon=args.horizon,
        max_folds=args.max_folds,
        progress=not args.json,
    )
    result = report(evaluation, horizon=args.horizon, max_folds=args.max_folds)
    if args.json:
        print(json.dumps(result, indent=2))
        return 0
    lines = [render(result)]
    if args.against:
        lines += compare(result, json.loads(args.against.read_text(encoding="utf-8")))
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
