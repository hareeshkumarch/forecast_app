from __future__ import annotations

import asyncio
import math
import uuid
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any

import polars as pl
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import NotFoundError, ValidationError
from app.forecasting.decisions import Grade, grade_for
from app.forecasting.metrics import accuracy_from_wmape
from app.models.entities import (
    ForecastMetric,
    ForecastPoint,
    ForecastRun,
    ForecastSeries,
    with_hours,
)
from app.models.enums import ExportFormat, PointKind, RunStatus
from app.reporting import exporter
from app.services import batch_service, lineage_service

MAX_COMBINED_RUNS = 8
TOP_LINE = exporter.TOP_LINE

CSV_SCHEMA: dict[str, type[pl.DataType]] = {
    "series": pl.Utf8,
    "period": pl.Utf8,
    "measure": pl.Utf8,
    "unit": pl.Utf8,
    "kind": pl.Utf8,
    "actual": pl.Float64,
    "forecast": pl.Float64,
    "lower_bound": pl.Float64,
    "upper_bound": pl.Float64,
    "validation": pl.Utf8,
    "run": pl.Utf8,
    "run_id": pl.Utf8,
    "input_version": pl.Utf8,
    "status": pl.Utf8,
    "note": pl.Utf8,
}


class Inclusion(StrEnum):
    INCLUDED = "included"
    INCOMPLETE = "incomplete"
    INCOMPATIBLE = "incompatible"


class ValidationBasis(StrEnum):
    ACTUALS = "actuals"
    BACKTEST = "backtest"
    UNMEASURED = "unmeasured"


@dataclass(frozen=True, slots=True)
class Validation:
    grade: Grade
    basis: ValidationBasis
    accuracy: float | None
    scored_through: date | None

    @property
    def summary(self) -> str:
        grade = self.grade.value.title()
        if self.accuracy is None:
            return f"{grade}: accuracy not measured yet"
        if self.basis is ValidationBasis.ACTUALS:
            through = f" through {self.scored_through.isoformat()}" if self.scored_through else ""
            return f"{grade}: {self.accuracy:.0f}% accurate against actuals{through}"
        return f"{grade}: {self.accuracy:.0f}% accurate in backtesting"


@dataclass(slots=True)
class CombinedMeasure:
    measure: str
    unit: str | None
    run: ForecastRun | None
    inclusion: Inclusion
    reason: str | None = None
    validation: Validation | None = None

    @property
    def label(self) -> str:
        return f"{self.measure} ({self.unit})" if self.unit else self.measure


@dataclass(slots=True)
class CombinedReport:
    title: str
    batch_id: uuid.UUID | None
    measures: list[CombinedMeasure]

    @property
    def included(self) -> list[tuple[CombinedMeasure, ForecastRun]]:
        return [
            (measure, measure.run)
            for measure in self.measures
            if measure.inclusion is Inclusion.INCLUDED and measure.run is not None
        ]

    @property
    def reference(self) -> ForecastRun | None:
        return next((run for _, run in self.included), None)


async def combine(
    session: AsyncSession,
    *,
    batch_id: uuid.UUID | None = None,
    run_ids: list[uuid.UUID] | None = None,
) -> CombinedReport:
    if (batch_id is None) == (not run_ids):
        raise ValidationError("Choose either a forecast batch or the runs to combine, not both.")

    if batch_id is not None:
        state = await batch_service.get_batch(session, batch_id)
        title = state.batch.name
        picked = [(measure.target_column, measure.unit, measure.run) for measure in state.measures]
    else:
        title, picked = await _picked_runs(session, list(dict.fromkeys(run_ids or [])))

    report = CombinedReport(title=title, batch_id=batch_id, measures=_assessed(picked))
    await _validate(session, report)
    return report


async def export(
    session: AsyncSession, report: CombinedReport, export_format: ExportFormat
) -> Path:
    if not report.included:
        raise ValidationError(
            "None of these runs has a finished forecast to report yet.",
            detail={
                "measures": [
                    {"measure": measure.measure, "reason": measure.reason}
                    for measure in report.measures
                ]
            },
        )

    rows = await _rows(session, report)
    path = settings.exports_dir / f"combined-{uuid.uuid4()}.{export_format.value}"
    await asyncio.to_thread(settings.ensure_directories)
    await asyncio.to_thread(_write, report, rows, path, export_format)
    return path


def combined_filename(report: CombinedReport, export_format: ExportFormat) -> str:
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in report.title).strip("-")
    return f"{safe or 'combined'}-combined.{export_format.value}"


async def _picked_runs(
    session: AsyncSession, run_ids: list[uuid.UUID]
) -> tuple[str, list[tuple[str, str | None, ForecastRun | None]]]:
    if len(run_ids) < 2:
        raise ValidationError("Choose at least two runs to combine.")
    if len(run_ids) > MAX_COMBINED_RUNS:
        raise ValidationError(f"A combined report takes at most {MAX_COMBINED_RUNS} runs.")

    found = {
        run.id: run
        for run in await session.scalars(select(ForecastRun).where(ForecastRun.id.in_(run_ids)))
    }
    missing = [str(run_id) for run_id in run_ids if run_id not in found]
    if missing:
        raise NotFoundError(f"No forecast run with id {', '.join(missing)}.")

    runs = [found[run_id] for run_id in run_ids]
    measures = ", ".join(dict.fromkeys(run.target_column for run in runs))
    return f"Combined plan: {measures}", [(run.target_column, run.unit, run) for run in runs]


def _assessed(picked: list[tuple[str, str | None, ForecastRun | None]]) -> list[CombinedMeasure]:
    reference: ForecastRun | None = None
    seen: dict[str, ForecastRun] = {}
    measures: list[CombinedMeasure] = []
    for measure, unit, run in picked:
        inclusion, reason = _inclusion(run, reference, seen.get(measure))
        if inclusion is Inclusion.INCLUDED and run is not None:
            reference = reference or run
            seen[measure] = run
        measures.append(CombinedMeasure(measure, unit, run, inclusion, reason))
    return measures


def _inclusion(
    run: ForecastRun | None, reference: ForecastRun | None, duplicate: ForecastRun | None
) -> tuple[Inclusion, str | None]:
    if run is None:
        return Inclusion.INCOMPLETE, "No run was started for this measure."
    if run.status is RunStatus.PENDING:
        return Inclusion.INCOMPLETE, "Waiting to start."
    if run.status is RunStatus.RUNNING:
        return Inclusion.INCOMPLETE, "Still running."
    if run.status is not RunStatus.COMPLETED:
        return Inclusion.INCOMPLETE, f"Failed: {run.error_message or 'no forecast was produced'}"
    if reference is None:
        return Inclusion.INCLUDED, None
    if run.frequency != reference.frequency:
        return Inclusion.INCOMPATIBLE, (
            f"Forecast {run.frequency.value} while this report is {reference.frequency.value}, "
            "so its periods do not line up."
        )
    if list(run.group_by or []) != list(reference.group_by or []):
        return Inclusion.INCOMPATIBLE, (
            f"Broken down by {_grouping(run)} while this report is broken down by "
            f"{_grouping(reference)}."
        )
    if duplicate is not None:
        return Inclusion.INCOMPATIBLE, (
            f"{run.target_column} is already in this report from “{duplicate.name}”."
        )
    return Inclusion.INCLUDED, None


def _grouping(run: ForecastRun) -> str:
    return " and ".join(run.group_by) if run.group_by else "nothing"


async def _validate(session: AsyncSession, report: CombinedReport) -> None:
    runs = [run for _, run in report.included]
    if not runs:
        return

    result = await session.execute(
        select(ForecastMetric.run_id, ForecastMetric.value).where(
            ForecastMetric.run_id.in_([run.id for run in runs]),
            ForecastMetric.name == "accuracy",
        )
    )
    backtested = dict(result.tuples().all())
    for measure, run in report.included:
        measure.validation = _validation(run, backtested.get(run.id))


def _validation(run: ForecastRun, backtested: float | None) -> Validation:
    realized = None
    if run.realized_wmape is not None:
        accuracy = accuracy_from_wmape(run.realized_wmape)
        realized = 0.0 if math.isnan(accuracy) else accuracy

    if realized is not None:
        return Validation(
            grade_for(realized), ValidationBasis.ACTUALS, realized, run.scored_through
        )
    if backtested is not None:
        return Validation(grade_for(backtested), ValidationBasis.BACKTEST, backtested, None)
    return Validation(grade_for(None), ValidationBasis.UNMEASURED, None, None)


async def _rows(session: AsyncSession, report: CombinedReport) -> dict[uuid.UUID, list[dict]]:
    runs = [run for _, run in report.included]
    refs = await lineage_service.version_refs(
        session, [run.dataset_version_id for run in runs if run.dataset_version_id is not None]
    )
    inputs = {
        run.id: ref.reference
        for run in runs
        if run.dataset_version_id is not None
        and (ref := refs.get(run.dataset_version_id)) is not None
    }
    result = await session.execute(
        select(ForecastPoint, ForecastSeries.label)
        .outerjoin(ForecastSeries, ForecastPoint.series_id == ForecastSeries.id)
        .where(
            ForecastPoint.run_id.in_([run.id for run in runs]),
            ForecastPoint.kind.in_([PointKind.ACTUAL, PointKind.FORECAST]),
        )
        .order_by(ForecastSeries.label.nulls_first(), ForecastPoint.period, ForecastPoint.kind)
    )

    pairs = result.all()
    for run in runs:
        with_hours([point for point, _ in pairs if point.run_id == run.id])
    rows: dict[uuid.UUID, list[dict]] = {run.id: [] for run in runs}
    for point, label in pairs:
        rows[point.run_id].append(
            {
                "series": label or TOP_LINE,
                "period": point.period.isoformat(),
                "kind": point.kind.value,
                "actual": point.actual,
                "forecast": point.forecast,
                "lower_bound": point.lower_bound,
                "upper_bound": point.upper_bound,
                "input_version": inputs.get(point.run_id),
            }
        )
    return rows


def _write(
    report: CombinedReport,
    rows: dict[uuid.UUID, list[dict]],
    path: Path,
    export_format: ExportFormat,
) -> None:
    if export_format is ExportFormat.CSV:
        frame = pl.DataFrame(_csv_rows(report, rows), schema=CSV_SCHEMA)
        exporter._disarmed(frame).write_csv(path)
        return

    from app.reporting import pdf

    pdf.build_combined(path, report, rows, max_rows=exporter.PDF_MAX_ROWS)


def _csv_rows(report: CombinedReport, rows: dict[uuid.UUID, list[dict]]) -> list[dict[str, Any]]:
    excluded = [
        {
            "measure": measure.measure,
            "unit": measure.unit,
            "run": measure.run.name if measure.run is not None else None,
            "run_id": str(measure.run.id) if measure.run is not None else None,
            "status": measure.inclusion.value,
            "note": measure.reason,
        }
        for measure in report.measures
        if measure.inclusion is not Inclusion.INCLUDED
    ]

    order = {run.id: index for index, (_, run) in enumerate(report.included)}
    aligned: list[dict[str, Any]] = []
    for measure, run in report.included:
        validation = measure.validation.summary if measure.validation is not None else None
        aligned.extend(
            {
                **row,
                "measure": measure.measure,
                "unit": measure.unit,
                "validation": validation,
                "run": run.name,
                "run_id": str(run.id),
                "status": Inclusion.INCLUDED.value,
                "order": order[run.id],
            }
            for row in rows.get(run.id, [])
        )
    aligned.sort(
        key=lambda row: (
            row["series"] != TOP_LINE,
            row["series"],
            row["period"],
            row["kind"] != PointKind.ACTUAL.value,
            row["order"],
        )
    )

    return [{name: row.get(name) for name in CSV_SCHEMA} for row in [*excluded, *aligned]]
