from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from app.models.enums import GapFill

FloatArray = npt.NDArray[np.float64]

INTERMITTENT_ZERO_SHARE = 0.30
OUTLIER_SIGMAS = 3.5
MIN_WINSORISE_POINTS = 5


@dataclass(frozen=True, slots=True)
class FillDecision:
    requested: GapFill
    applied: GapFill
    zero_share: float | None

    def as_dict(self) -> dict[str, object]:
        return {
            "requested": self.requested.value,
            "applied": self.applied.value,
            "zero_share": None if self.zero_share is None else round(self.zero_share, 4),
            "zero_fill_at_or_above": INTERMITTENT_ZERO_SHARE,
        }


def decide_fill(values: FloatArray, requested: GapFill) -> FillDecision:
    finite = values[np.isfinite(values)]
    zero_share = float(np.mean(np.isclose(finite, 0.0))) if finite.size else None
    if requested is not GapFill.AUTO:
        return FillDecision(requested, requested, zero_share)
    if zero_share is None or zero_share >= INTERMITTENT_ZERO_SHARE:
        return FillDecision(requested, GapFill.ZERO, zero_share)
    return FillDecision(requested, GapFill.INTERPOLATE, zero_share)


def resolve_fill(values: FloatArray, requested: GapFill) -> GapFill:
    return decide_fill(values, requested).applied


def fill_gaps(values: FloatArray, fill: GapFill) -> FloatArray:
    array = np.asarray(values, dtype=float).copy()
    holes = ~np.isfinite(array)
    if not np.any(holes):
        return array

    applied = resolve_fill(array, fill)
    if applied is GapFill.NONE:
        return array

    known = np.flatnonzero(~holes)
    if known.size == 0 or applied is GapFill.ZERO:
        array[holes] = 0.0
        return array

    array[holes] = np.interp(np.flatnonzero(holes), known, array[known])
    return array


def impute_censored(values: FloatArray, censored: npt.NDArray[np.bool_] | None) -> FloatArray:
    array = np.asarray(values, dtype=float).copy()
    if censored is None or not np.any(censored):
        return array

    known = np.flatnonzero(~censored & np.isfinite(array))
    if known.size == 0:
        return array

    holes = np.flatnonzero(censored)
    estimate = np.interp(holes, known, array[known])
    recorded = array[holes]
    array[holes] = np.where(np.isfinite(recorded), np.maximum(recorded, estimate), estimate)
    return array


def winsorise(values: FloatArray, sigmas: float = OUTLIER_SIGMAS) -> FloatArray:
    array = np.asarray(values, dtype=float)
    finite = array[np.isfinite(array)]
    if finite.size < MIN_WINSORISE_POINTS:
        return array.copy()

    centre = float(np.median(finite))
    deviation = float(np.median(np.abs(finite - centre)))
    if deviation <= 0:
        return array.copy()

    spread = 1.4826 * deviation * sigmas
    return np.clip(array, centre - spread, centre + spread)


@dataclass(slots=True, frozen=True)
class Preparation:
    fill: GapFill = GapFill.NONE
    winsorise_sigmas: float | None = None

    @property
    def is_identity(self) -> bool:
        return self.fill is GapFill.NONE and self.winsorise_sigmas is None

    def apply(self, window: FloatArray) -> FloatArray:
        array = np.asarray(window, dtype=float)
        if self.fill is not GapFill.NONE:
            array = fill_gaps(array, self.fill)
        if self.winsorise_sigmas is not None:
            array = winsorise(array, self.winsorise_sigmas)
        return np.asarray(array, dtype=float)
