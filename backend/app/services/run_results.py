from __future__ import annotations

import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.numbers import finite, fit, storable
from app.datasets.profiler import is_currency_like
from app.forecasting.engine import (
    ForecastOutput,
)
from app.insights.engine import build_context, generate_insights
from app.insights.llm import (
    LlmUsageRecord,
    llm_enabled,
    rewrite_insights,
)
from app.models.entities import (
    CategoryForecast,
    ForecastDriver,
    ForecastMetric,
    ForecastPoint,
    ForecastRun,
    ForecastSeries,
    Insight,
    LlmUsageEvent,
    ModelCandidate,
    RegionalForecast,
)
from app.models.enums import (
    ModelKind,
    PointKind,
    RunStatus,
)
from app.services import (
    insight_service,
)


async def _persist_output(session: AsyncSession, run: ForecastRun, output: ForecastOutput) -> None:
    await _clear_results(session, run.id)

    run.selected_model = ModelKind(output.selected_model)
    run.selection_rationale = output.selection_rationale
    run.leading_columns = [
        {"name": link.name, "lag": link.lag, "direction": link.direction}
        for link in output.leading_columns
    ]
    run.used_fallback = output.used_fallback
    run.fallback_reason = output.fallback_reason
    run.history_start = output.history_periods[0] if output.history_periods else None
    run.history_end = output.history_periods[-1] if output.history_periods else None
    run.forecast_start = output.forecast_periods[0] if output.forecast_periods else None
    run.forecast_end = output.forecast_periods[-1] if output.forecast_periods else None
    run.options = {**(run.options or {}), **storable(output.diagnostics)}

    for candidate in output.candidates:
        session.add(
            ModelCandidate(
                run_id=run.id,
                model=ModelKind(candidate["model"]),
                rank=int(candidate["rank"]),
                selected=bool(candidate["selected"]),
                mae=finite(candidate["mae"]),
                rmse=finite(candidate["rmse"]),
                smape=finite(candidate["smape"]),
                wmape=finite(candidate["wmape"]),
                mase=finite(candidate.get("mase")),
                winkler=finite(candidate.get("winkler")),
                score=finite(candidate["score"]),
                folds=int(candidate["folds"]),
                fit_seconds=finite(candidate["fit_seconds"]),
                params=storable(candidate["params"]),
                failed=bool(candidate["failed"]),
                failure_reason=candidate["failure_reason"],
                folds_planned=int(candidate["folds_planned"]),
                folds_failed=int(candidate["folds_failed"]),
                folds_unconverged=int(candidate["folds_unconverged"]),
                budget_seconds=finite(candidate["budget_seconds"]),
                stopped_by_budget=bool(candidate["stopped_by_budget"]),
            )
        )

    previous = await _previous_metrics(session, run)
    for name, raw in output.metrics.items():
        value = finite(raw)
        if value is None:
            continue
        session.add(
            ForecastMetric(
                run_id=run.id,
                name=name,
                value=value,
                unit=_metric_unit(name),
                previous_value=finite(previous.get(name)),
            )
        )

    for index, period in enumerate(output.history_periods):
        fitted = output.fitted_values[index] if index < len(output.fitted_values) else None
        session.add(
            ForecastPoint(
                run_id=run.id,
                period=period,
                kind=PointKind.ACTUAL,
                actual=finite(output.history_values[index]),
                forecast=finite(fitted),
            )
        )

    for index, period in enumerate(output.forecast_periods):
        session.add(
            ForecastPoint(
                run_id=run.id,
                period=period,
                kind=PointKind.FORECAST,
                forecast=finite(output.point_forecast[index]),
                lower_bound=finite(output.lower_bound[index]),
                upper_bound=finite(output.upper_bound[index]),
                best_case=finite(output.best_case[index]),
                base_case=finite(output.base_case[index]),
                worst_case=finite(output.worst_case[index]),
            )
        )

    for segment in output.regions:
        session.add(
            RegionalForecast(
                run_id=run.id,
                region=fit(segment.label, 120),
                forecast_value=finite(segment.forecast_value) or 0.0,
                prior_year_value=finite(segment.prior_year_value),
                change_vs_last_year=finite(segment.change_vs_last_year),
                accuracy=finite(segment.accuracy),
                share=finite(segment.share) or 0.0,
                model=ModelKind(segment.model) if segment.model else None,
                accuracy_measured=segment.accuracy_measured,
            )
        )

    for rank, segment in enumerate(output.categories, start=1):
        session.add(
            CategoryForecast(
                run_id=run.id,
                category=fit(segment.label, 120),
                forecast_value=finite(segment.forecast_value) or 0.0,
                prior_year_value=finite(segment.prior_year_value),
                share=finite(segment.share) or 0.0,
                change_vs_last_year=finite(segment.change_vs_last_year),
                accuracy=finite(segment.accuracy),
                rank=rank,
            )
        )

    for rank, driver in enumerate(output.drivers, start=1):
        session.add(
            ForecastDriver(
                run_id=run.id,
                driver=driver.name,
                impact_value=finite(driver.impact_value) or 0.0,
                impact_pct=finite(driver.impact_pct) or 0.0,
                change_vs_last_year=finite(driver.change_vs_last_year),
                direction=driver.direction,
                trend=driver.trend,
                rank=rank,
                method=driver.method,
            )
        )

    await session.flush()


async def _persist_insights(
    session: AsyncSession,
    run: ForecastRun,
    output: ForecastOutput,
    llm_config: dict[str, object] | None = None,
) -> None:
    previous_accuracy = (await _previous_metrics(session, run)).get("accuracy")

    context = build_context(
        output,
        frequency=run.frequency,
        confidence_level=run.confidence_level,
        previous_accuracy=previous_accuracy,
        currency_like=_looks_like_currency(run.target_column),
    )
    insights = generate_insights(context)

    computed = [(item.title, item.explanation, item.suggested_action) for item in insights]

    usage: list[LlmUsageRecord] = []
    if llm_enabled(llm_config):
        insights = rewrite_insights(insights, llm_config=llm_config, usage_sink=usage)

    applied = {record.insight_type for record in usage if record.applied}

    for rank, (insight, source) in enumerate(zip(insights, computed, strict=True), start=1):
        source_title, source_explanation, source_action = source
        session.add(
            Insight(
                run_id=run.id,
                type=insight.type,
                severity=insight.severity,
                title=insight.title,
                explanation=insight.explanation,
                suggested_action=insight.suggested_action,
                source_title=source_title,
                source_explanation=source_explanation,
                source_action=source_action,
                metric_name=insight.metric_name,
                metric_value=finite(insight.metric_value) or 0.0,
                metric_unit=insight.metric_unit,
                supporting_data=storable(insight.supporting_data),
                rank=rank,
                generated_at=insight.generated_at,
                llm_rewritten=insight.type.value in applied,
            )
        )

    insight_service.record_usage(session, run.id, usage)

    await session.flush()


async def _previous_metrics(session: AsyncSession, run: ForecastRun) -> dict[str, float]:
    result = await session.execute(
        select(ForecastRun)
        .where(
            ForecastRun.dataset_id == run.dataset_id,
            ForecastRun.id != run.id,
            ForecastRun.status == RunStatus.COMPLETED,
        )
        .order_by(ForecastRun.completed_at.desc().nullslast())
        .limit(1)
    )
    previous = result.scalar_one_or_none()
    if previous is None:
        return {}

    metrics = await session.execute(
        select(ForecastMetric).where(ForecastMetric.run_id == previous.id)
    )
    return {metric.name: metric.value for metric in metrics.scalars().all()}


async def _clear_results(session: AsyncSession, run_id: uuid.UUID) -> None:
    for model in (
        ModelCandidate,
        ForecastMetric,
        ForecastPoint,
        ForecastSeries,
        RegionalForecast,
        CategoryForecast,
        ForecastDriver,
        Insight,
        LlmUsageEvent,
    ):
        await session.execute(delete(model).where(model.run_id == run_id))


def _metric_unit(name: str) -> str:
    if name in ("smape", "wmape", "accuracy", "seasonal_strength"):
        return "percent"
    if name in ("backtest_folds", "seasonal_period"):
        return "count"
    if name == "mase":
        return "ratio"
    return "absolute"


def _looks_like_currency(column: str) -> bool:
    return is_currency_like(column)
