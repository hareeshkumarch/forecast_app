from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ValidationError
from app.models.entities import (
    ForecastDriver,
    ForecastPoint,
    period_through,
    with_hours,
)
from app.models.enums import (
    PointKind,
    RunStatus,
)
from app.services.run_queries import get_run

SIMULATION_BAND_WIDENING = 0.5


async def points_for_run(
    session: AsyncSession,
    run_id: uuid.UUID,
    *,
    start: date | None = None,
    end: date | None = None,
    series_id: uuid.UUID | None = None,
) -> list[ForecastPoint]:
    statement = select(ForecastPoint).where(
        ForecastPoint.run_id == run_id,
        ForecastPoint.series_id == series_id
        if series_id is not None
        else ForecastPoint.series_id.is_(None),
    )
    if start is not None:
        statement = statement.where(ForecastPoint.period >= start)
    if end is not None:
        statement = statement.where(period_through(ForecastPoint.period, end))

    result = await session.execute(statement.order_by(ForecastPoint.period, ForecastPoint.kind))
    return with_hours(list(result.scalars().all()))


async def driver_leverage(session: AsyncSession, run_id: uuid.UUID) -> dict[str, float]:
    result = await session.execute(
        select(ForecastDriver.driver, ForecastDriver.impact_pct).where(
            ForecastDriver.run_id == run_id
        )
    )
    return {name: max(0.0, min(float(pct or 0.0) / 100.0, 1.0)) for name, pct in result.all()}


def _driver_scale(multipliers: dict[str, float], leverage: dict[str, float]) -> float:
    scale = 1.0
    for name, multiplier in multipliers.items():
        scale *= 1.0 + leverage.get(name, 0.0) * (multiplier - 1.0)
    return max(scale, 0.0)


async def simulate_what_if(
    session: AsyncSession,
    run_id: uuid.UUID,
    *,
    volume_multiplier: float = 1.0,
    target_shift_pct: float = 0.0,
    driver_multipliers: dict[str, float] | None = None,
) -> dict[str, Any]:
    run = await get_run(session, run_id)
    if run.status is not RunStatus.COMPLETED:
        raise ValidationError("Only completed forecast runs can be simulated.")

    points = await points_for_run(session, run.id)
    forecast_points = [p for p in points if p.kind is PointKind.FORECAST]

    if not forecast_points:
        raise ValidationError("This forecast run has no forecast points to simulate.")

    driver_mults = dict(driver_multipliers or {})
    leverage = await driver_leverage(session, run.id)

    unknown = sorted(set(driver_mults) - set(leverage))
    if unknown:
        known = ", ".join(sorted(leverage)) or "none"
        raise ValidationError(
            f"This run has no driver named {', '.join(unknown)}. Available drivers: {known}."
        )

    effective_shift = 1.0 + (target_shift_pct / 100.0)
    effective_scale = volume_multiplier * effective_shift * _driver_scale(driver_mults, leverage)

    simulated_points = []
    baseline_total = 0.0
    simulated_total = 0.0
    simulated_best_total = 0.0
    simulated_worst_total = 0.0

    intervention = abs(effective_scale - 1.0)
    widening = 1.0 + SIMULATION_BAND_WIDENING * intervention

    def scaled(value: float | None, base: float, simulated: float) -> float | None:
        if value is None:
            return None
        offset = (float(value) - base) * effective_scale
        return simulated + offset * widening

    for point in sorted(forecast_points, key=lambda p: p.period):
        base = float(point.forecast or 0.0)
        sim = base * effective_scale
        low = scaled(point.lower_bound, base, sim)
        high = scaled(point.upper_bound, base, sim)
        best = scaled(point.best_case, base, sim)
        worst = scaled(point.worst_case, base, sim)
        best = best if best is not None else (high if high is not None else sim)
        worst = worst if worst is not None else (low if low is not None else sim)

        delta = sim - base
        delta_pct = (delta / abs(base) * 100.0) if base != 0 else 0.0

        baseline_total += base
        simulated_total += sim
        simulated_best_total += best
        simulated_worst_total += worst

        simulated_points.append(
            {
                "period": point.period,
                "baseline_forecast": round(base, 4),
                "simulated_forecast": round(sim, 4),
                "simulated_lower_bound": round(low, 4) if low is not None else None,
                "simulated_upper_bound": round(high, 4) if high is not None else None,
                "simulated_best_case": round(best, 4) if best is not None else None,
                "simulated_worst_case": round(worst, 4) if worst is not None else None,
                "delta": round(delta, 4),
                "delta_pct": round(delta_pct, 2),
            }
        )

    total_delta = simulated_total - baseline_total
    total_delta_pct = (total_delta / abs(baseline_total) * 100.0) if baseline_total != 0 else 0.0

    return {
        "run_id": run.id,
        "volume_multiplier": volume_multiplier,
        "target_shift_pct": target_shift_pct,
        "driver_multipliers": driver_mults,
        "baseline_total": round(baseline_total, 4),
        "simulated_total": round(simulated_total, 4),
        "total_delta": round(total_delta, 4),
        "total_delta_pct": round(total_delta_pct, 2),
        "simulated_best_case_total": round(simulated_best_total, 4),
        "simulated_worst_case_total": round(simulated_worst_total, 4),
        "method": "repriced_from_measured_leverage",
        "intervention_size": round(intervention, 4),
        "points": simulated_points,
    }
