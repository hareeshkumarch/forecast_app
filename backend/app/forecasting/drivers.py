from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time

import numpy as np
import numpy.typing as npt

from app.forecasting.frequency import add_periods, seasonal_period
from app.models.enums import ForecastFrequency

FloatArray = npt.NDArray[np.float64]

OBSERVATIONS_PER_DRIVER = 20
MAX_DRIVERS = 4

MIN_ROWS_AFTER_LAG = 12

STOCKED_OUT_BELOW = 0.9


@dataclass(slots=True)
class DriverLink:
    name: str
    lag: int
    strength: float

    @property
    def direction(self) -> str:
        return "up" if self.strength >= 0 else "down"


@dataclass(slots=True)
class DriverPanel:
    links: list[DriverLink] = field(default_factory=list)
    series: dict[str, FloatArray] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.links)

    @property
    def names(self) -> list[str]:
        return [link.name for link in self.links]

    def columns(self, length: int) -> dict[str, FloatArray]:
        out: dict[str, FloatArray] = {}

        for link in self.links:
            raw = self.series.get(link.name)
            if raw is None:
                continue

            shifted = np.full(length, np.nan)
            available = min(length - link.lag, raw.size)
            if available > 0:
                shifted[link.lag : link.lag + available] = raw[:available]
            out[f"driver_{link.name}_lag_{link.lag}"] = shifted

        return out

    def project_future(self, horizon: int, frequency: ForecastFrequency) -> DriverPanel:
        if horizon <= 0 or not self.series:
            return DriverPanel(links=list(self.links), series=dict(self.series))

        period = seasonal_period(frequency)
        projected_series: dict[str, FloatArray] = {}

        for name, values in self.series.items():
            observed = np.flatnonzero(np.isfinite(values)).astype(float)
            finite = values[observed.astype(int)] if observed.size else values[:0]
            future_x = np.arange(values.size, values.size + horizon, dtype=float)

            if finite.size < 3:
                filler = float(finite[-1]) if finite.size else 0.0
                projected_series[name] = np.concatenate([values, np.full(horizon, filler)])
                continue

            if finite.size >= 4:
                slope, intercept = np.polyfit(observed, finite, 1)
            else:
                slope, intercept = 0.0, float(np.mean(finite))

            future_trend = slope * future_x + intercept

            if period > 1 and finite.size >= 2 * period:
                detrended = finite - (slope * observed + intercept)
                phases = (observed % period).astype(int)
                seasonal_pattern = np.array(
                    [
                        float(np.mean(detrended[phases == phase]))
                        if np.any(phases == phase)
                        else 0.0
                        for phase in range(period)
                    ]
                )
                seasonal_pattern -= np.mean(seasonal_pattern)
                future_seasonal = np.array(
                    [seasonal_pattern[int(step) % period] for step in future_x]
                )
            else:
                future_seasonal = np.zeros(horizon)

            projected_series[name] = np.concatenate([values, future_trend + future_seasonal])

        return DriverPanel(links=list(self.links), series=projected_series)


PERIOD_WORDS: dict[ForecastFrequency, tuple[str, str]] = {
    ForecastFrequency.HOURLY: ("hour", "hours"),
    ForecastFrequency.DAILY: ("day", "days"),
    ForecastFrequency.WEEKLY: ("week", "weeks"),
    ForecastFrequency.MONTHLY: ("month", "months"),
    ForecastFrequency.QUARTERLY: ("quarter", "quarters"),
    ForecastFrequency.YEARLY: ("year", "years"),
}


def _listed(phrases: list[str]) -> str:
    if len(phrases) == 1:
        return phrases[0]
    return ", ".join(phrases[:-1]) + f" and {phrases[-1]}"


def describe(links: list[DriverLink], frequency: ForecastFrequency, target: str) -> str:
    singular, plural = PERIOD_WORDS.get(frequency, ("period", "periods"))
    leading = [
        f"{link.name} from {link.lag} {singular if link.lag == 1 else plural} earlier"
        for link in links
        if link.lag > 0
    ]
    planned = [link.name for link in links if link.lag == 0]

    sentences: list[str] = []
    if leading:
        sentences.append(
            f"It also read {_listed(leading)}, which your history shows moving before "
            f"{target} does."
        )
    if planned:
        sentences.append(
            f"It used the published {_listed(planned)} for every period it forecast, as known "
            "when each forecast, and each backtest, was issued."
        )
    return " ".join(sentences)


def _spearman(left: FloatArray, right: FloatArray) -> float:
    usable = np.isfinite(left) & np.isfinite(right)
    if int(usable.sum()) < MIN_ROWS_AFTER_LAG:
        return 0.0

    x, y = left[usable], right[usable]
    if np.ptp(x) == 0 or np.ptp(y) == 0:
        return 0.0

    rank_x = np.argsort(np.argsort(x)).astype(float)
    rank_y = np.argsort(np.argsort(y)).astype(float)
    rank_x -= rank_x.mean()
    rank_y -= rank_y.mean()

    denominator = math.sqrt(float(rank_x @ rank_x) * float(rank_y @ rank_y))
    if denominator == 0.0:
        return 0.0
    return float(rank_x @ rank_y) / denominator


def significant_at(n_pairs: int) -> float:
    if n_pairs < MIN_ROWS_AFTER_LAG:
        return 1.0
    return min(1.0, 1.96 / math.sqrt(n_pairs - 1))


def admissible_lags(horizon: int, n_observations: int, frequency: ForecastFrequency) -> list[int]:
    period = seasonal_period(frequency)
    ceiling = horizon + max(period, 1)
    return [
        lag for lag in range(horizon, ceiling + 1) if n_observations - lag >= MIN_ROWS_AFTER_LAG
    ]


def budget(n_observations: int) -> int:
    return max(0, min(MAX_DRIVERS, n_observations // OBSERVATIONS_PER_DRIVER))


def build_panel(
    target: FloatArray,
    candidates: dict[str, FloatArray],
    *,
    horizon: int,
    frequency: ForecastFrequency,
) -> DriverPanel:
    n = int(target.size)
    allowance = budget(n)
    if allowance == 0 or not candidates:
        return DriverPanel()

    lags = admissible_lags(horizon, n, frequency)
    if not lags:
        return DriverPanel()

    target_change = np.diff(target, prepend=np.nan)

    found: list[tuple[DriverLink, FloatArray]] = []

    for name, raw in candidates.items():
        column = np.asarray(raw, dtype=np.float64)
        if column.size != n or not np.isfinite(column).any():
            continue

        change = np.diff(column, prepend=np.nan)

        best: tuple[float, int] | None = None
        for lag in lags:
            shifted = np.full(n, np.nan)
            shifted[lag:] = change[: n - lag]

            strength = _spearman(shifted, target_change)
            pairs = int((np.isfinite(shifted) & np.isfinite(target_change)).sum())
            if abs(strength) < significant_at(pairs):
                continue
            if best is None or abs(strength) > abs(best[0]):
                best = (strength, lag)

        if best is not None:
            found.append((DriverLink(name=name, lag=best[1], strength=best[0]), column))

    found.sort(key=lambda item: abs(item[0].strength), reverse=True)
    kept = found[:allowance]

    return DriverPanel(
        links=[link for link, _ in kept],
        series={link.name: column for link, column in kept},
    )


def issue_moment(period: date, frequency: ForecastFrequency) -> datetime:
    return datetime.combine(add_periods(period, 1, frequency), time.min, tzinfo=UTC)


@dataclass(slots=True, frozen=True)
class Vintages:
    published: tuple[datetime, ...]
    dates: tuple[date, ...]
    values: tuple[float, ...]

    @classmethod
    def of(cls, readings: Iterable[tuple[datetime, date, float]]) -> Vintages:
        ordered = sorted(readings, key=lambda reading: (reading[0], reading[1]))
        return cls(
            published=tuple(reading[0] for reading in ordered),
            dates=tuple(reading[1] for reading in ordered),
            values=tuple(float(reading[2]) for reading in ordered),
        )

    @property
    def versions(self) -> int:
        return len(set(self.published))

    def known(self, moment: datetime, periods: Sequence[date]) -> FloatArray:
        latest: dict[date, float] = {}
        for index in range(bisect_right(self.published, moment)):
            latest[self.dates[index]] = self.values[index]
        return np.array([latest.get(period, np.nan) for period in periods], dtype=float)

    def held(self, moment: datetime, periods: Sequence[date]) -> FloatArray | None:
        column = self.known(moment, periods)
        if column.size == 0 or not np.isfinite(column[0]):
            return None
        for index in range(1, column.size):
            if not np.isfinite(column[index]):
                column[index] = column[index - 1]
        return column


def stocked_out(availability: Vintages, moment: datetime, periods: Sequence[date]) -> list[bool]:
    share = availability.known(moment, periods)
    return [bool(np.isfinite(value) and value < STOCKED_OUT_BELOW) for value in share]


@dataclass(slots=True, frozen=True)
class KnownFuture:
    vintages: dict[str, Vintages]
    issued_at: datetime

    @property
    def versions(self) -> int:
        return len({moment for vintage in self.vintages.values() for moment in vintage.published})

    def columns(
        self,
        window: Sequence[date],
        horizon: int,
        frequency: ForecastFrequency,
        *,
        latest: bool,
    ) -> dict[str, FloatArray]:
        moment = (
            self.issued_at if latest else min(self.issued_at, issue_moment(window[-1], frequency))
        )
        span = [
            *window,
            *(add_periods(window[-1], step, frequency) for step in range(1, horizon + 1)),
        ]
        held = {name: vintage.held(moment, span) for name, vintage in self.vintages.items()}
        return {name: column for name, column in held.items() if column is not None}


@dataclass(slots=True)
class DriverSource:
    periods: list[date]
    columns: dict[str, FloatArray]
    horizon: int
    frequency: ForecastFrequency
    known: KnownFuture | None = None
    _at: dict[date, int] = field(init=False, default_factory=dict)

    def __post_init__(self) -> None:
        self._at = {period: index for index, period in enumerate(self.periods)}

    def __bool__(self) -> bool:
        return bool(self.columns) or self.known is not None

    def without_known(self) -> DriverSource:
        return DriverSource(self.periods, self.columns, self.horizon, self.frequency)

    def panel_for(self, target: FloatArray, window: list[date]) -> DriverPanel:
        if not window:
            return DriverPanel()

        discovered = self._discovered(target, window)
        if self.known is None:
            return discovered

        planned = self.known.columns(
            window, self.horizon, self.frequency, latest=window[-1] >= self.periods[-1]
        )
        target_change = np.diff(target, prepend=np.nan)
        links = [
            DriverLink(
                name=name,
                lag=0,
                strength=_spearman(np.diff(column[: target.size], prepend=np.nan), target_change),
            )
            for name, column in planned.items()
        ][: budget(target.size)]
        kept = [link for link in discovered.links if link.name not in planned][
            : max(0, budget(target.size) - len(links))
        ]

        return DriverPanel(
            links=[*links, *kept],
            series={
                **{link.name: discovered.series[link.name] for link in kept},
                **{link.name: planned[link.name] for link in links},
            },
        )

    def _discovered(self, target: FloatArray, window: list[date]) -> DriverPanel:
        if not self.columns:
            return DriverPanel()

        start = self._at.get(window[0])
        if start is None:
            return DriverPanel()
        stop = start + len(window)

        discovered = build_panel(
            target,
            {name: column[start:stop] for name, column in self.columns.items()},
            horizon=self.horizon,
            frequency=self.frequency,
        )
        if not discovered:
            return DriverPanel()

        return DriverPanel(
            links=discovered.links,
            series={link.name: self.columns[link.name][start:] for link in discovered.links},
        )
