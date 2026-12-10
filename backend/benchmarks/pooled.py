from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

import numpy as np

from app.forecasting.features import _calendar_features
from app.forecasting.frequency import SEASONAL_PERIODS, add_periods
from app.forecasting.models import RANDOM_STATE
from app.models.enums import ForecastFrequency

NAME = "pooled_boosting"
MAX_IDENTIFIED = 250
ORIGIN_SEASONS = 6
MAX_LAGS = 26
MIN_ROWS = 50


@dataclass(slots=True, frozen=True)
class History:
    key: str
    periods: Sequence[date]
    values: np.ndarray


@dataclass(slots=True, frozen=True)
class Design:
    frequency: ForecastFrequency
    horizon: int
    identified: bool

    @property
    def period(self) -> int:
        return SEASONAL_PERIODS[self.frequency]

    @property
    def lags(self) -> int:
        return min(max(self.period, 4), MAX_LAGS)

    def rows(
        self, code: int, history: History, scaled: np.ndarray, origin: int, leads: range
    ) -> list[list[float]]:
        lags = [scaled[origin - j] if origin - j >= 0 else math.nan for j in range(self.lags)]
        seen = scaled[: origin + 1]
        recent = seen[-self.period :]
        targets = [add_periods(history.periods[origin], lead, self.frequency) for lead in leads]
        calendar = _calendar_features(targets, self.frequency)
        prefix = [
            *([float(code)] if self.identified else []),
            *lags,
            float(np.mean(recent)),
            float(np.mean(seen[-3:])),
            float(origin + 1),
            float(np.mean(seen == 0.0)),
        ]
        rows: list[list[float]] = []
        for position, lead in enumerate(leads):
            anchor = origin + lead - self.period * math.ceil(lead / self.period)
            rows.append(
                [
                    *prefix,
                    float(lead),
                    scaled[anchor] if anchor >= 0 else math.nan,
                    *(float(column[position]) for column in calendar.values()),
                ]
            )
        return rows


def pooled_forecasts(
    histories: Sequence[History], frequency: ForecastFrequency, horizon: int
) -> dict[str, np.ndarray]:
    from sklearn.ensemble import HistGradientBoostingRegressor

    usable = [history for history in histories if history.values.size >= 2]
    design = Design(frequency, horizon, identified=len(usable) <= MAX_IDENTIFIED)
    features: list[list[float]] = []
    targets: list[float] = []
    scales: list[float] = []

    for code, history in enumerate(usable):
        scale = float(np.mean(np.abs(history.values))) or 1.0
        scales.append(scale)
        scaled = history.values / scale
        last = scaled.size - 1
        for origin in range(max(0, last - horizon - ORIGIN_SEASONS * design.period), last):
            leads = range(1, min(horizon, last - origin) + 1)
            features += design.rows(code, history, scaled, origin, leads)
            targets += [float(scaled[origin + lead]) for lead in leads]

    if len(targets) < MIN_ROWS:
        return {}

    model = HistGradientBoostingRegressor(
        learning_rate=0.05,
        max_iter=300,
        max_leaf_nodes=31,
        min_samples_leaf=20,
        l2_regularization=1.0,
        categorical_features=[0] if design.identified else None,
        early_stopping=False,
        random_state=RANDOM_STATE,
    )
    model.fit(np.asarray(features, dtype=float), np.asarray(targets, dtype=float))

    forecasts: dict[str, np.ndarray] = {}
    for code, (history, scale) in enumerate(zip(usable, scales, strict=True)):
        scaled = history.values / scale
        rows = design.rows(code, history, scaled, scaled.size - 1, range(1, horizon + 1))
        predicted = model.predict(np.asarray(rows, dtype=float)) * scale
        if np.all(history.values >= 0):
            predicted = np.maximum(predicted, 0.0)
        forecasts[history.key] = np.asarray(predicted, dtype=float)
    return forecasts
