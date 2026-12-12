from __future__ import annotations

import asyncio
import uuid
from datetime import date
from pathlib import Path

import polars as pl
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import ValidationError
from app.core.logging import get_logger
from app.database.base import utcnow
from app.forecasting.frequency import as_moment
from app.forecasting.hierarchy import leaf_depth
from app.models.entities import (
    CategoryForecast,
    ExportJob,
    ForecastDriver,
    ForecastMetric,
    ForecastPoint,
    ForecastRun,
    ForecastSeries,
    RegionalForecast,
)
from app.models.enums import (
    ActualsCheck,
    ArtifactKind,
    ExportFormat,
    ExportStatus,
    ForecastFrequency,
    PointKind,
)
from app.services import artifact_service, forecast_service, lineage_service

logger = get_logger(__name__)

MEDIA_TYPES: dict[ExportFormat, str] = {
    ExportFormat.CSV: "text/csv",
    ExportFormat.PDF: "application/pdf",
}

PDF_MAX_ROWS = 120

CHECK_DETAIL: dict[ActualsCheck, str] = {
    ActualsCheck.AGREES: "agrees with the history this run trained on where the two overlap",
    ActualsCheck.DIFFERS: "differs from the history this run trained on; it was chosen by hand",
    ActualsCheck.NO_OVERLAP: "shares no history with the training data to check it against",
}


async def create_export(
    session: AsyncSession, run_id: uuid.UUID, export_format: ExportFormat
) -> ExportJob:
    run = await forecast_service.get_run(session, run_id)

    job = ExportJob(run_id=run.id, format=export_format, status=ExportStatus.PENDING)
    session.add(job)
    await session.flush()

    try:
        lineage = await lineage_service.lineage_of(session, run)
        rows = await _collect_rows(session, run, lineage)
        if not rows:
            raise ValidationError("This run has no forecast points to export.")

        sheets = await _summary_sheets(session, run, lineage)
        path = settings.exports_dir / f"{run.id}-{job.id}.{export_format.value}"

        await asyncio.to_thread(settings.ensure_directories)
        await asyncio.to_thread(_write, rows, path, export_format, run, sheets)

        job.status = ExportStatus.READY
        job.file_path = str(path)
        job.file_size_bytes = (await asyncio.to_thread(path.stat)).st_size
        job.content_sha256 = await asyncio.to_thread(lineage_service.content_digest, path)
        job.row_count = len(rows)
        job.completed_at = utcnow()
        await artifact_service.record(session, path, ArtifactKind.EXPORT, job.content_sha256)
    except Exception as exc:
        logger.exception("Export failed for run %s", run_id)
        job.status = ExportStatus.FAILED
        job.error_message = (getattr(exc, "message", None) or str(exc))[:1000]
        await session.flush()
        raise

    await session.flush()
    return job


TOP_LINE = "Total"


async def _collect_rows(
    session: AsyncSession, run: ForecastRun, lineage: lineage_service.Lineage
) -> list[dict]:
    trained_on = _reference(lineage.trained_on)
    scored_against = _reference(lineage.scored_against)
    result = await session.execute(
        select(ForecastPoint, ForecastSeries.label)
        .outerjoin(ForecastSeries, ForecastPoint.series_id == ForecastSeries.id)
        .where(ForecastPoint.run_id == run.id)
        .order_by(ForecastSeries.label.nulls_first(), ForecastPoint.period, ForecastPoint.kind)
    )

    return [
        {
            "series": label or TOP_LINE,
            "period": _period_text(point.period, run.frequency),
            "kind": point.kind.value,
            "actual": point.actual,
            "forecast": point.forecast,
            "lower_bound": point.lower_bound,
            "upper_bound": point.upper_bound,
            "best_case": point.best_case,
            "base_case": point.base_case,
            "worst_case": point.worst_case,
            "input_version": trained_on,
            "actual_source": (
                trained_on
                if point.kind is PointKind.ACTUAL
                else scored_against
                if point.actual is not None
                else None
            ),
        }
        for point, label in result.all()
    ]


def _reference(ref: lineage_service.VersionRef | None) -> str | None:
    return None if ref is None else ref.reference


def _lineage_rows(lineage: lineage_service.Lineage) -> list[dict]:
    rows: list[dict] = []
    if lineage.trained_on is not None:
        version = lineage.trained_on.version
        span = f"{_day(version.date_range_start)} to {_day(version.date_range_end)}"
        rows.append(
            {
                "role": "Trained on",
                "source": lineage.trained_on.reference,
                "detail": (
                    f"{version.row_count:,} rows, {span}; "
                    f"mapping {version.config_sha256[: lineage_service.SHORT_DIGEST]}"
                ),
            }
        )
    if lineage.actuals is not None:
        held = lineage.actuals
        rows.append(
            {
                "role": "Actuals feed",
                "source": held.feed.name,
                "detail": (
                    f"{held.periods} period(s) through {_day(held.last_period)}, "
                    f"{held.revised} revised, from {held.sources} source dataset(s)"
                ),
            }
        )
    if lineage.scored_against is not None:
        rows.append(
            {
                "role": "Graded against",
                "source": lineage.scored_against.reference,
                "detail": "" if lineage.check is None else CHECK_DETAIL[lineage.check],
            }
        )
    return rows


def _period_text(value: date, frequency: ForecastFrequency) -> str:
    return (as_moment(value) if frequency is ForecastFrequency.HOURLY else value).isoformat()


def _day(value: date | None) -> str:
    return "an unknown date" if value is None else value.isoformat()


async def _summary_sheets(
    session: AsyncSession, run: ForecastRun, lineage: lineage_service.Lineage
) -> dict[str, list[dict]]:
    metrics = await session.execute(select(ForecastMetric).where(ForecastMetric.run_id == run.id))
    regions = await session.execute(
        select(RegionalForecast).where(RegionalForecast.run_id == run.id)
    )
    categories = await session.execute(
        select(CategoryForecast)
        .where(CategoryForecast.run_id == run.id)
        .order_by(CategoryForecast.rank)
    )
    drivers = await session.execute(
        select(ForecastDriver).where(ForecastDriver.run_id == run.id).order_by(ForecastDriver.rank)
    )

    series = await _leaf_series(session, run)

    return {
        "series": [
            {
                "series": s.label,
                "forecast": s.forecast_total,
                "wmape_pct": s.wmape,
                "value_at_risk": (
                    abs(s.forecast_total) * s.wmape / 100.0 if s.wmape is not None else None
                ),
                "measured": s.accuracy_measured,
            }
            for s in series
        ],
        "metrics": [
            {"name": m.name, "value": m.value, "unit": m.unit, "previous_value": m.previous_value}
            for m in metrics.scalars().all()
        ],
        "regions": [
            {
                "region": r.region,
                "forecast": r.forecast_value,
                "change_vs_last_year_pct": r.change_vs_last_year,
                "accuracy_pct": r.accuracy,
                "share_pct": r.share,
            }
            for r in regions.scalars().all()
        ],
        "categories": [
            {
                "category": c.category,
                "forecast": c.forecast_value,
                "share_pct": c.share,
                "change_vs_last_year_pct": c.change_vs_last_year,
            }
            for c in categories.scalars().all()
        ],
        "drivers": [
            {
                "driver": d.driver,
                "impact": d.impact_value,
                "impact_pct": d.impact_pct,
                "direction": d.direction,
                "method": d.method,
            }
            for d in drivers.scalars().all()
        ],
        "lineage": _lineage_rows(lineage),
    }


async def _leaf_series(session: AsyncSession, run: ForecastRun) -> list[ForecastSeries]:
    leaves = leaf_depth(run.group_by)
    if leaves == 0:
        return []

    result = await session.execute(
        select(ForecastSeries)
        .where(ForecastSeries.run_id == run.id, ForecastSeries.level == leaves)
        .order_by(
            ForecastSeries.wmape.is_(None).asc(),
            (func.abs(ForecastSeries.forecast_total) * ForecastSeries.wmape).desc(),
        )
    )
    return list(result.scalars().all())


FORMULA_LEAD = r"^[=+\-@\t\r]"


def _disarmed(frame: pl.DataFrame) -> pl.DataFrame:
    text = [
        name for name, dtype in zip(frame.columns, frame.dtypes, strict=True) if dtype == pl.Utf8
    ]
    if not text:
        return frame
    return frame.with_columns(
        pl.when(pl.col(name).str.contains(FORMULA_LEAD))
        .then(pl.lit("'") + pl.col(name))
        .otherwise(pl.col(name))
        .alias(name)
        for name in text
    )


def _write(
    rows: list[dict],
    path: Path,
    export_format: ExportFormat,
    run: ForecastRun,
    sheets: dict[str, list[dict]],
) -> None:
    if export_format is ExportFormat.CSV:
        _disarmed(pl.DataFrame(rows, infer_schema_length=None)).write_csv(path)
        return

    from app.reporting import pdf

    pdf.build(path, run, rows, sheets, max_rows=PDF_MAX_ROWS)


def export_media_type(export_format: ExportFormat) -> str:
    return MEDIA_TYPES[export_format]


def export_filename(run: ForecastRun, export_format: ExportFormat) -> str:
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in run.name).strip("-")
    return f"{safe or 'forecast'}-{run.id.hex[:8]}.{export_format.value}"
