from __future__ import annotations

import asyncio
from dataclasses import dataclass, fields
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ForecastError
from app.core.logging import get_logger
from app.core.security import (
    CredentialDecryptionError,
    decrypt_credentials,
    encrypt_credentials,
)
from app.datasets import quality, queries
from app.datasets.profiler import natural_aggregation
from app.forecasting.drivers import KnownFuture, Vintages, stocked_out
from app.forecasting.engine import (
    ForecastInput,
    SegmentInput,
    SeriesInput,
)
from app.forecasting.preparation import Preparation
from app.models.entities import (
    Dataset,
    ForecastRun,
)
from app.models.enums import (
    ColumnRole,
    GapFill,
    IssueSeverity,
    OutlierTreatment,
)
from app.services import (
    dataset_service,
    driver_service,
    lineage_service,
)
from app.services.actuals_service import TOTAL_KEY
from app.services.job_runner import as_utc

logger = get_logger(__name__)


@dataclass(slots=True)
class RunOverrides:
    max_folds: int | None = None
    max_series: int | None = None
    metric_weights: dict[str, float] | None = None
    sarimax_order: list[int] | None = None
    gbm_max_depth: int | None = None
    gbm_learning_rate: float | None = None
    candidate_models: list[str] | None = None
    prophet_changepoint_prior_scale: float | None = None
    outlier_mad_threshold: float | None = None
    complexity_penalty_scale: float | None = None
    driver_columns: list[str] | None = None
    known_future_drivers: list[str] | None = None
    availability_driver: str | None = None
    llm_provider: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = None
    llm_base_url: str | None = None
    llm_input_cost_per_million: float | None = None
    llm_output_cost_per_million: float | None = None

    SECRET_FIELDS = ("llm_api_key",)

    def is_empty(self) -> bool:
        return all(getattr(self, f.name) is None for f in fields(self))

    def to_stored(self) -> dict[str, object]:
        stored: dict[str, object] = {}
        secrets: dict[str, str] = {}

        for field_def in fields(self):
            value = getattr(self, field_def.name)
            if value is None:
                continue
            if field_def.name in RunOverrides.SECRET_FIELDS:
                secrets[field_def.name] = str(value)
            else:
                stored[field_def.name] = value

        if secrets:
            ciphertext, _ = encrypt_credentials(secrets)
            stored["_secrets"] = ciphertext
        return stored

    @classmethod
    def from_stored(cls, stored: dict[str, object] | None) -> RunOverrides:
        if not stored:
            return cls()

        known = {field_def.name for field_def in fields(cls)}
        values = {key: value for key, value in stored.items() if key in known}

        ciphertext = stored.get("_secrets")
        if isinstance(ciphertext, str):
            try:
                values.update(decrypt_credentials(ciphertext))
            except CredentialDecryptionError:
                logger.warning("Could not decrypt the stored run options; continuing without them.")

        return cls(**values)  # type: ignore[arg-type]

    def llm_config(self) -> dict[str, object] | None:
        if not any(
            value is not None
            for value in (
                self.llm_api_key,
                self.llm_input_cost_per_million,
                self.llm_output_cost_per_million,
            )
        ):
            return None
        return {
            "llm_provider": self.llm_provider,
            "llm_api_key": self.llm_api_key,
            "llm_model": self.llm_model,
            "llm_base_url": self.llm_base_url,
            "llm_input_cost_per_million": self.llm_input_cost_per_million,
            "llm_output_cost_per_million": self.llm_output_cost_per_million,
        }


WINSORISE_SIGMAS = 6.0


@dataclass(slots=True, frozen=True)
class RunInputs:
    parquet_path: Path
    pinned: lineage_service.PinnedInput | None
    driver_candidates: list[str]
    known: KnownFuture | None
    availability: Vintages | None


async def _inputs(session: AsyncSession, run: ForecastRun) -> RunInputs:
    dataset = await dataset_service.get_dataset(session, run.dataset_id)
    pinned = await lineage_service.pinned_input(session, run)
    overrides = RunOverrides.from_stored(run.options)
    issued_at = as_utc(run.created_at)
    known = await driver_service.known_future(
        session, run.dataset_id, overrides.known_future_drivers or [], issued_at
    )
    availability = (
        (
            await driver_service.vintages(
                session,
                run.dataset_id,
                overrides.availability_driver,
                keys=[TOTAL_KEY],
                issued_at=issued_at,
            )
        ).get(TOTAL_KEY)
        if overrides.availability_driver
        else None
    )
    return RunInputs(
        parquet_path=lineage_service.input_path(dataset, pinned),
        pinned=pinned,
        driver_candidates=_driver_candidates(run, dataset),
        known=known,
        availability=availability,
    )


async def _payload(run: ForecastRun, inputs: RunInputs) -> ForecastInput:
    await lineage_service.verify_input(inputs.parquet_path, inputs.pinned)
    return await asyncio.to_thread(
        _build_payload,
        run,
        inputs.parquet_path,
        inputs.driver_candidates,
        inputs.known,
        inputs.availability,
    )


def _driver_candidates(run: ForecastRun, dataset: Dataset) -> list[str]:
    overrides = RunOverrides.from_stored(run.options)
    spoken_for = {
        run.time_column,
        run.target_column,
        run.weight_column,
        run.region_column,
        run.category_column,
        *(run.group_by or []),
    }

    measures = [
        column.name
        for column in dataset.columns
        if (column.role is ColumnRole.MEASURE or column.kind.value in ("numeric", "float", "int"))
        and column.name not in spoken_for
    ]

    if overrides.driver_columns:
        allowed = set(overrides.driver_columns)
        return [col for col in measures if col in allowed]
    return measures


def _build_payload(
    run: ForecastRun,
    parquet_path: Path,
    driver_candidates: list[str] | None = None,
    known: KnownFuture | None = None,
    availability: Vintages | None = None,
) -> ForecastInput:
    series = queries.aggregate_series(
        parquet_path,
        run.time_column,
        run.target_column,
        run.frequency,
        weight_column=run.weight_column,
        aggregation=run.aggregation,
    )

    report = quality.build_report(
        rows_scanned=series.rows_scanned,
        rows_usable=series.rows_usable,
        duplicate_rows=series.duplicate_rows,
        row_counts=series.row_counts,
        periods=series.periods,
        values=series.values,
        frequency=run.frequency,
        fill=run.gap_fill,
    )

    if report.blocked:
        severe = [issue for issue in report.issues if issue.severity is IssueSeverity.SEVERE]
        raise ForecastError(
            "This series cannot be forecast as configured. "
            + " ".join(f"{issue.message} {issue.remedy}" for issue in severe),
            detail={"issues": [issue.as_dict() for issue in severe]},
        )

    aligned = quality.align_calendar(
        series.periods, series.values, series.weights, run.frequency, run.gap_fill
    )
    periods, values, weights = aligned.periods, aligned.values, aligned.weights

    overrides = RunOverrides.from_stored(run.options)

    preparation = Preparation(
        fill=run.gap_fill if aligned.missing and aligned.regular else GapFill.NONE,
        winsorise_sigmas=(
            (overrides.outlier_mad_threshold or WINSORISE_SIGMAS)
            if run.outlier_treatment is OutlierTreatment.WINSORISE
            else None
        ),
    )
    fill = quality.decide_fill(values, run.gap_fill)
    fill_applied = fill.applied if preparation.fill is not GapFill.NONE else GapFill.NONE

    regions = _segments(parquet_path, run, run.region_column)
    categories = _segments(parquet_path, run, run.category_column)

    drivers = queries.aggregate_candidate_drivers(
        parquet_path,
        run.time_column,
        driver_candidates or [],
        run.frequency,
        periods,
        aggregation=run.aggregation,
        per_column={name: natural_aggregation(name) for name in driver_candidates or []},
    )

    return ForecastInput(
        series=SeriesInput(periods=periods, values=values, weights=weights),
        preparation=preparation,
        drivers=drivers,
        known_future=known,
        stocked_out=(
            stocked_out(availability, as_utc(run.created_at), periods) if availability else None
        ),
        target_label=run.target_column,
        quality={
            **report.as_dict(),
            "fill_applied": fill_applied.value,
            "fill_policy": {**fill.as_dict(), "applied": fill_applied.value},
            "aggregation": run.aggregation.value,
            "outlier_treatment": run.outlier_treatment.value,
        },
        frequency=run.frequency,
        horizon=run.horizon,
        confidence_level=run.confidence_level,
        regions=regions,
        categories=categories,
        aggregation=run.aggregation,
        max_folds=overrides.max_folds,
        metric_weights=overrides.metric_weights,
        model_options={
            "sarimax_order": overrides.sarimax_order,
            "gbm_max_depth": overrides.gbm_max_depth,
            "gbm_learning_rate": overrides.gbm_learning_rate,
            "candidate_models": overrides.candidate_models,
            "prophet_changepoint_prior_scale": overrides.prophet_changepoint_prior_scale,
            "complexity_penalty_scale": overrides.complexity_penalty_scale,
            "outlier_mad_threshold": overrides.outlier_mad_threshold,
        },
    )


def _segments(parquet_path: Path, run: ForecastRun, column: str | None) -> list[SegmentInput]:
    if not column:
        return []

    totals = queries.aggregate_segments(
        parquet_path,
        run.time_column,
        run.target_column,
        column,
        run.frequency,
        aggregation=run.aggregation,
    )
    return [
        SegmentInput(
            label=t.label,
            current_total=t.current_total,
            prior_total=t.prior_total,
            series=t.series,
            periods=t.periods,
            values=t.values,
            counts=t.counts,
        )
        for t in totals
    ]
