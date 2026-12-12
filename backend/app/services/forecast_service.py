from __future__ import annotations

import asyncio
import math
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import cache
from app.core.config import settings
from app.core.errors import ForecastError, ValidationError
from app.core.logging import get_logger, log_context, request_id
from app.core.storage import file_exists
from app.core.workspace import active, in_workspace
from app.database.base import utcnow
from app.database.session import session_scope
from app.datasets import queries
from app.forecasting.engine import (
    RECONCILABLE_AGGREGATIONS,
    ForecastInput,
    ForecastOutput,
    InsufficientDataError,
    run_forecast,
)
from app.insights.llm import (
    require_approved_destination,
)
from app.models.entities import (
    ExportJob,
    ForecastPoint,
    ForecastRun,
)
from app.models.enums import (
    ColumnKind,
    ForecastFrequency,
    GapFill,
    MeasureAggregation,
    ModelKind,
    OutlierTreatment,
    PlanTrigger,
    PointKind,
    RunStatus,
)
from app.services import (
    dataset_service,
    job_runner,
    lineage_service,
    run_log,
)
from app.services.job_runner import ProgressEvent, as_utc, executors, publish_progress
from app.services.run_attempts import (
    Attempt as Attempt,
)
from app.services.run_attempts import (
    _announce_requeue,
    _fence,
    _last_sign_of_life,
    _record_terminal,
    _requeued,
    _stale_before,
    claim_attempt,
    complete_run,
    mark_failed,
    run_attempt,
    still_ours,
)
from app.services.run_attempts import (
    attempt_token as attempt_token,
)
from app.services.run_attempts import (
    beat as beat,
)
from app.services.run_attempts import (
    release_held_attempts as release_held_attempts,
)
from app.services.run_inputs import (
    WINSORISE_SIGMAS as WINSORISE_SIGMAS,
)
from app.services.run_inputs import (
    RunOverrides,
    _inputs,
    _payload,
)
from app.services.run_queries import (
    DEFAULT_RUN_SORT as DEFAULT_RUN_SORT,
)
from app.services.run_queries import (
    MAX_RUN_PAGE as MAX_RUN_PAGE,
)
from app.services.run_queries import (
    RUN_SORTS as RUN_SORTS,
)
from app.services.run_queries import (
    RUN_STATES as RUN_STATES,
)
from app.services.run_queries import (
    get_run,
    get_run_state,
    run_for_idempotency_key,
)
from app.services.run_queries import (
    latest_completed_run as latest_completed_run,
)
from app.services.run_queries import (
    list_runs as list_runs,
)
from app.services.run_queries import (
    resolve_run as resolve_run,
)
from app.services.run_requests import (
    GroupingPreview as GroupingPreview,
)
from app.services.run_requests import (
    _admission_for,
    _require_combinable,
    _saved_aggregation,
    _validated_aggregation,
    _validated_drivers,
    _validated_grain,
    _validated_horizon,
    _validated_models,
    _validated_published,
)
from app.services.run_requests import (
    preview_grouping as preview_grouping,
)
from app.services.run_results import (
    _clear_results,
    _persist_insights,
    _persist_output,
)
from app.services.run_simulation import (
    points_for_run as points_for_run,
)
from app.services.run_simulation import (
    simulate_what_if as simulate_what_if,
)

logger = get_logger(__name__)


async def create_or_join_run(
    session: AsyncSession, *, idempotency_key: str | None, **fields: Any
) -> tuple[ForecastRun, bool]:
    existing = await run_for_idempotency_key(session, idempotency_key)
    if existing is not None:
        return existing, False

    try:
        async with session.begin_nested():
            run = await create_run(session, idempotency_key=idempotency_key, **fields)
    except IntegrityError:
        winner = await run_for_idempotency_key(session, idempotency_key)
        if winner is None:
            raise
        return winner, False

    return run, True


async def create_run(
    session: AsyncSession,
    *,
    created_by_user_id: uuid.UUID | None = None,
    dataset_id: uuid.UUID,
    name: str | None = None,
    time_column: str | None = None,
    target_column: str | None = None,
    weight_column: str | None = None,
    region_column: str | None = None,
    category_column: str | None = None,
    group_by: list[str] | None = None,
    frequency: ForecastFrequency | None = None,
    horizon: int | None = None,
    confidence_level: float = 0.8,
    aggregation: MeasureAggregation | None = None,
    gap_fill: GapFill = GapFill.AUTO,
    outlier_treatment: OutlierTreatment = OutlierTreatment.NONE,
    max_folds: int | None = None,
    max_series: int | None = None,
    metric_weights: dict[str, float] | None = None,
    sarimax_order: list[int] | None = None,
    gbm_max_depth: int | None = None,
    gbm_learning_rate: float | None = None,
    candidate_models: list[str] | None = None,
    prophet_changepoint_prior_scale: float | None = None,
    outlier_mad_threshold: float | None = None,
    complexity_penalty_scale: float | None = None,
    driver_columns: list[str] | None = None,
    known_future_drivers: list[str] | None = None,
    availability_driver: str | None = None,
    llm_provider: str | None = None,
    llm_api_key: str | None = None,
    llm_model: str | None = None,
    llm_base_url: str | None = None,
    llm_input_cost_per_million: float | None = None,
    llm_output_cost_per_million: float | None = None,
    idempotency_key: str | None = None,
    retry_of_run_id: uuid.UUID | None = None,
    unit: str | None = None,
    batch_id: uuid.UUID | None = None,
    plan_id: uuid.UUID | None = None,
    plan_trigger: PlanTrigger | None = None,
) -> ForecastRun:
    dataset = await dataset_service.get_dataset(session, dataset_id)

    if not await file_exists(dataset.parquet_path):
        raise ValidationError(
            "This dataset has no stored data file. Re-upload it before forecasting."
        )

    resolved_time = time_column or dataset.time_column
    resolved_target = target_column or dataset.target_column
    resolved_frequency = frequency or dataset.frequency or ForecastFrequency.MONTHLY
    resolved_horizon = horizon or dataset.horizon or 6

    if not resolved_time:
        raise ValidationError("No time column is configured. Select one before running a forecast.")
    if not resolved_target:
        raise ValidationError(
            "No target column is configured. Select one before running a forecast."
        )

    available = {column.name for column in dataset.columns}
    for label, value in (
        ("time", resolved_time),
        ("target", resolved_target),
        ("weight", weight_column),
        ("region", region_column),
        ("category", category_column),
    ):
        if value and value not in available:
            raise ValidationError(
                f"'{value}' is not a column in this dataset (selected as the {label} column).",
                detail={"available_columns": sorted(available)},
            )

    kinds = {column.name: column.kind for column in dataset.columns}
    dataset_service.require_kind(kinds, resolved_time, ColumnKind.DATE, "time")
    dataset_service.require_kind(kinds, resolved_target, ColumnKind.NUMERIC, "target")
    dataset_service.require_kind(kinds, weight_column, ColumnKind.NUMERIC, "weight")

    grain = _validated_grain(group_by, available, resolved_time, resolved_target)
    resolved_aggregation = _validated_aggregation(
        aggregation or _saved_aggregation(dataset, resolved_target), resolved_target
    )
    _require_combinable(resolved_aggregation, grain, region_column, category_column)
    _validated_drivers(driver_columns, kinds)
    await _validated_published(session, dataset.id, known_future_drivers, availability_driver)
    _validated_models(candidate_models)
    resolved_horizon = _validated_horizon(
        resolved_horizon, dataset, resolved_frequency, requested=horizon is not None
    )

    if resolved_aggregation in RECONCILABLE_AGGREGATIONS and (
        region_column is None or category_column is None
    ):
        guessed_region, guessed_category = dataset_service.guess_segment_columns(dataset)
        region_column = region_column or guessed_region
        category_column = category_column or guessed_category

    decision = await _admission_for(dataset, grain)
    if not decision.accepted:
        raise ValidationError(decision.message, detail=decision.as_dict())

    overrides = RunOverrides(
        max_folds=max_folds,
        max_series=max_series,
        metric_weights=metric_weights,
        sarimax_order=sarimax_order,
        gbm_max_depth=gbm_max_depth,
        gbm_learning_rate=gbm_learning_rate,
        candidate_models=candidate_models,
        prophet_changepoint_prior_scale=prophet_changepoint_prior_scale,
        outlier_mad_threshold=outlier_mad_threshold,
        complexity_penalty_scale=complexity_penalty_scale,
        driver_columns=driver_columns,
        known_future_drivers=known_future_drivers,
        availability_driver=availability_driver,
        llm_provider=llm_provider,
        llm_api_key=llm_api_key,
        llm_model=llm_model,
        llm_base_url=llm_base_url,
        llm_input_cost_per_million=llm_input_cost_per_million,
        llm_output_cost_per_million=llm_output_cost_per_million,
    )
    require_approved_destination(overrides.llm_config())
    version = await lineage_service.current_version(session, dataset)

    run = ForecastRun(
        dataset_id=dataset.id,
        created_by_user_id=created_by_user_id,
        name=name or f"{dataset.name} forecast",
        status=RunStatus.PENDING,
        progress=0.0,
        stage="queued",
        time_column=resolved_time,
        target_column=resolved_target,
        weight_column=weight_column,
        region_column=region_column,
        category_column=category_column,
        group_by=grain,
        frequency=resolved_frequency,
        horizon=resolved_horizon,
        confidence_level=confidence_level,
        aggregation=resolved_aggregation,
        gap_fill=gap_fill,
        outlier_treatment=outlier_treatment,
        idempotency_key=idempotency_key,
        retry_of_run_id=retry_of_run_id,
        unit=unit,
        batch_id=batch_id,
        plan_id=plan_id,
        plan_trigger=plan_trigger,
        dataset_version_id=None if version is None else version.id,
    )
    session.add(run)
    await session.flush()

    run.options = {**overrides.to_stored(), "admission": decision.as_dict()}
    await session.flush()

    logger.info(
        "Forecast run %s requested on %s",
        run.id,
        dataset.name,
        extra={
            "event": "run_requested",
            "run_id": run.id,
            "run_name": run.name,
            "dataset": dataset.name,
        },
    )
    publish_progress(
        ProgressEvent(
            run_id=run.id,
            status=RunStatus.PENDING,
            progress=0.0,
            stage="queued",
            message="Forecast queued.",
        )
    )
    return run


async def retry_run(
    session: AsyncSession,
    run_id: uuid.UUID,
    *,
    idempotency_key: str | None = None,
) -> ForecastRun:
    original = await get_run_state(session, run_id)
    if original.status != RunStatus.FAILED:
        raise ValidationError("Only failed forecast runs can be retried.")

    existing = await run_for_idempotency_key(session, idempotency_key)
    if existing is not None:
        return existing

    overrides = RunOverrides.from_stored(original.options)
    return await create_run(
        session,
        dataset_id=original.dataset_id,
        name=f"{original.name} retry"[:200],
        time_column=original.time_column,
        target_column=original.target_column,
        weight_column=original.weight_column,
        region_column=original.region_column,
        category_column=original.category_column,
        group_by=list(original.group_by or []),
        frequency=original.frequency,
        horizon=original.horizon,
        confidence_level=original.confidence_level,
        aggregation=original.aggregation,
        gap_fill=original.gap_fill,
        outlier_treatment=original.outlier_treatment,
        max_folds=overrides.max_folds,
        max_series=overrides.max_series,
        metric_weights=overrides.metric_weights,
        sarimax_order=overrides.sarimax_order,
        gbm_max_depth=overrides.gbm_max_depth,
        gbm_learning_rate=overrides.gbm_learning_rate,
        candidate_models=overrides.candidate_models,
        prophet_changepoint_prior_scale=overrides.prophet_changepoint_prior_scale,
        outlier_mad_threshold=overrides.outlier_mad_threshold,
        complexity_penalty_scale=overrides.complexity_penalty_scale,
        driver_columns=overrides.driver_columns,
        known_future_drivers=overrides.known_future_drivers,
        availability_driver=overrides.availability_driver,
        llm_provider=overrides.llm_provider,
        llm_api_key=overrides.llm_api_key,
        llm_model=overrides.llm_model,
        llm_base_url=overrides.llm_base_url,
        llm_input_cost_per_million=overrides.llm_input_cost_per_million,
        llm_output_cost_per_million=overrides.llm_output_cost_per_million,
        idempotency_key=idempotency_key,
        retry_of_run_id=original.id,
        unit=original.unit,
        batch_id=original.batch_id,
        plan_id=original.plan_id,
        plan_trigger=original.plan_trigger,
    )


_background_tasks: dict[uuid.UUID, asyncio.Task[RunStatus]] = {}


UNDELIVERED_GRACE_SECONDS = 10


RECONCILE_BATCH = 100


@dataclass(slots=True)
class Reconciled:
    requeued: int = 0
    abandoned: int = 0
    delivered: int = 0
    undeliverable: int = 0

    def __bool__(self) -> bool:
        return bool(self.requeued or self.abandoned or self.delivered or self.undeliverable)


def in_flight() -> list[asyncio.Task[Any]]:
    return list(_background_tasks.values())


def _abandoned_message() -> str:
    tries = settings.forecast_max_attempts
    attempts = "its only attempt" if tries == 1 else f"all {tries} attempts"
    return f"The forecast stopped responding on {attempts}. Retry it to use the same configuration."


async def _recover_stale(report: Reconciled) -> None:
    now = utcnow()
    stale = and_(
        ForecastRun.status == RunStatus.RUNNING,
        _last_sign_of_life() < _stale_before(now),
    )
    message = _abandoned_message()
    async with session_scope() as session:
        requeued = (
            await session.execute(
                update(ForecastRun)
                .where(stale, ForecastRun.attempt < settings.forecast_max_attempts)
                .values(**_requeued(now))
                .returning(ForecastRun.id, ForecastRun.attempt)
            )
        ).all()
        abandoned = (
            await session.execute(
                update(ForecastRun)
                .where(stale)
                .values(
                    status=RunStatus.FAILED,
                    stage="interrupted",
                    error_message=message,
                    completed_at=now,
                    updated_at=now,
                )
                .returning(ForecastRun.id, ForecastRun.started_at, ForecastRun.progress)
            )
        ).all()

    for run_id, attempt in requeued:
        logger.warning(
            "Forecast run %s stopped reporting during attempt %d; queued it again.",
            run_id,
            attempt,
            extra={"event": "run_requeued", "run_id": run_id, "attempt": attempt},
        )
        await _announce_requeue(run_id)
        await _deliver(run_id, waiting_since=now, dispatched_at=None, report=report)
    for run_id, started_at, progress in abandoned:
        logger.error(
            "Forecast run %s stopped reporting on its last attempt; failed it.",
            run_id,
            extra={"event": "run_interrupted", "run_id": run_id},
        )
        _record_terminal(
            RunStatus.FAILED, started_at=started_at, finished_at=now, label="interrupted"
        )
        publish_progress(
            ProgressEvent(
                run_id=run_id,
                status=RunStatus.FAILED,
                progress=progress,
                stage="interrupted",
                message="Forecast interrupted.",
                error=message,
            )
        )
    report.requeued += len(requeued)
    report.abandoned += len(abandoned)


async def _redeliver(report: Reconciled) -> None:
    now = utcnow()
    due = (
        select(ForecastRun.id, ForecastRun.updated_at, ForecastRun.dispatched_at)
        .where(
            ForecastRun.status == RunStatus.PENDING,
            or_(
                and_(
                    ForecastRun.dispatched_at.is_(None),
                    ForecastRun.updated_at < now - timedelta(seconds=UNDELIVERED_GRACE_SECONDS),
                ),
                ForecastRun.dispatched_at < _stale_before(now),
            ),
        )
        .order_by(ForecastRun.created_at)
        .limit(RECONCILE_BATCH)
    )
    async with session_scope() as session:
        rows = (await session.execute(due)).all()

    for run_id, waiting_since, dispatched_at in rows:
        await _deliver(
            run_id, waiting_since=waiting_since, dispatched_at=dispatched_at, report=report
        )


async def _deliver(
    run_id: uuid.UUID,
    *,
    waiting_since: datetime,
    dispatched_at: datetime | None,
    report: Reconciled,
) -> None:
    try:
        task_id = await _hand_over(run_id)
    except Exception:
        deadline = utcnow() - timedelta(seconds=settings.forecast_dispatch_deadline_seconds)
        if dispatched_at is None and as_utc(waiting_since) < deadline:
            minutes = settings.forecast_dispatch_deadline_seconds // 60
            await mark_failed(
                run_id,
                ForecastError(
                    f"The forecast could not be handed to a worker: the job broker was "
                    f"unreachable for {minutes} minutes."
                ),
            )
            report.undeliverable += 1
        else:
            logger.warning("Could not hand forecast run %s to a worker yet", run_id, exc_info=True)
        return

    async with session_scope() as session:
        values: dict[str, Any] = {"dispatched_at": utcnow()}
        if task_id is not None:
            values["task_id"] = task_id
        await session.execute(update(ForecastRun).where(ForecastRun.id == run_id).values(**values))
    logger.info("Forecast run %s handed to a worker by the reconciler", run_id)
    report.delivered += 1


async def reconcile_runs() -> Reconciled:
    report = Reconciled()
    await _recover_stale(report)
    await _redeliver(report)
    return report


def _start_locally(run_id: uuid.UUID) -> None:
    current = _background_tasks.get(run_id)
    if current is not None and not current.done():
        return

    task = asyncio.create_task(execute_run(run_id))
    _background_tasks[run_id] = task

    def discard(done: asyncio.Task[RunStatus]) -> None:
        if _background_tasks.get(run_id) is done:
            _background_tasks.pop(run_id, None)

    task.add_done_callback(discard)


async def _workspace_of(run_id: uuid.UUID) -> uuid.UUID | None:
    current = active()
    if current is not None:
        return current
    async with session_scope() as session:
        return await session.scalar(
            select(ForecastRun.workspace_id).where(ForecastRun.id == run_id)
        )


async def _hand_over(run_id: uuid.UUID) -> str | None:
    if not settings.distributed:
        _start_locally(run_id)
        return None

    from app.workers.tasks import run_forecast_task

    owner = await _workspace_of(run_id)
    queued = await asyncio.to_thread(
        run_forecast_task.apply_async,
        args=[str(run_id), request_id.get()],
        kwargs={"workspace_id": str(owner) if owner else None},
        task_id=str(run_id),
    )
    return str(queued.id)


async def dispatch_run(session: AsyncSession, run: ForecastRun) -> None:
    try:
        task_id = await _hand_over(run.id)
    except Exception:
        logger.warning(
            "Could not hand forecast run %s to a worker; it stays queued and delivery is retried.",
            run.id,
            exc_info=True,
        )
        return

    run.dispatched_at = utcnow()
    if task_id is not None:
        run.task_id = task_id
        logger.info("Forecast run %s queued as task %s", run.id, task_id)
    await session.commit()


async def cancel_run(session: AsyncSession, run_id: uuid.UUID) -> ForecastRun:
    run = await get_run_state(session, run_id)

    if run.status in (RunStatus.COMPLETED, RunStatus.FAILED):
        raise ValidationError(f"This run already finished with status '{run.status.value}'.")

    if settings.distributed and run.task_id:
        from app.workers.celery_app import celery_app

        task_ids = [run.task_id]
        if run.group_by:
            from app.services.series_service import cancellation_task_ids

            requested = RunOverrides.from_stored(run.options).max_series
            task_ids.extend(cancellation_task_ids(run_id, queries.series_limit(requested)))

        try:
            await asyncio.to_thread(
                celery_app.control.revoke,
                task_ids,
                terminate=True,
                signal="SIGTERM",
            )
        except Exception:
            logger.warning("Could not deliver revoke for run %s", run_id, exc_info=True)
    elif task := _background_tasks.get(run_id):
        task.cancel()

    run.status = RunStatus.FAILED
    run.stage = "cancelled"
    run.error_message = "Cancelled before it finished."
    run.completed_at = utcnow()
    await session.flush()

    _record_terminal(
        RunStatus.FAILED,
        started_at=run.started_at,
        finished_at=run.completed_at,
        label="cancelled",
    )

    publish_progress(
        ProgressEvent(
            run_id=run_id,
            status=RunStatus.FAILED,
            progress=run.progress,
            stage="cancelled",
            message="Forecast cancelled.",
            error="Cancelled before it finished.",
        )
    )
    return run


@dataclass(slots=True)
class RemovedRuns:
    run_ids: list[uuid.UUID]
    task_ids: list[str]
    export_paths: list[Path]

    async def clean_up(self) -> None:
        from app.services.progress_relay import forget_progress

        for run_id in self.run_ids:
            await forget_progress(run_id)
            cache.forget_run(run_id)

        if settings.distributed and self.task_ids:
            from app.workers.celery_app import celery_app

            for task_id in self.task_ids:
                try:
                    await asyncio.to_thread(celery_app.backend.forget, task_id)
                except Exception:
                    logger.warning("Could not clear Celery result %s", task_id, exc_info=True)

        await asyncio.gather(*(_remove_export_file(path) for path in self.export_paths))


async def _remove_runs(session: AsyncSession, run_ids: list[uuid.UUID]) -> RemovedRuns:
    exported = await session.scalars(
        select(ExportJob.file_path).where(ExportJob.run_id.in_(run_ids))
    )
    export_paths = [Path(path) for path in exported if path]
    tasks = await session.scalars(select(ForecastRun.task_id).where(ForecastRun.id.in_(run_ids)))
    task_ids = [task_id for task_id in tasks if task_id]

    for run_id in run_ids:
        await _clear_results(session, run_id)
    await session.execute(delete(ExportJob).where(ExportJob.run_id.in_(run_ids)))
    await session.execute(delete(ForecastRun).where(ForecastRun.id.in_(run_ids)))
    return RemovedRuns(run_ids=run_ids, task_ids=task_ids, export_paths=export_paths)


async def delete_runs_of_dataset(session: AsyncSession, dataset_id: uuid.UUID) -> RemovedRuns:
    run_ids = list(
        await session.scalars(select(ForecastRun.id).where(ForecastRun.dataset_id == dataset_id))
    )
    return await _remove_runs(session, run_ids)


async def delete_run(session: AsyncSession, run_id: uuid.UUID) -> None:
    run = await get_run_state(session, run_id)
    if run.status not in (RunStatus.COMPLETED, RunStatus.FAILED):
        raise ValidationError("A forecast must finish or be cancelled before it can be cleared.")

    removed = await _remove_runs(session, [run_id])
    await session.commit()
    await removed.clean_up()


async def _remove_export_file(path: Path) -> None:
    root = settings.exports_dir.resolve()
    resolved = path.resolve()
    if resolved != root and root not in resolved.parents:
        logger.warning("Refused to remove an export outside %s: %s", root, resolved)
        return
    try:
        await asyncio.to_thread(resolved.unlink, missing_ok=True)
    except OSError:
        logger.warning("Could not remove export %s", resolved, exc_info=True)


REPRODUCTION_TOLERANCE = 1e-9


@dataclass(slots=True, frozen=True)
class Reproduction:
    run_id: uuid.UUID
    version: int
    model: ModelKind | None
    reproduced_model: ModelKind
    periods: int
    max_difference: float

    @property
    def matched(self) -> bool:
        return self.model is self.reproduced_model and self.max_difference <= REPRODUCTION_TOLERANCE


async def reproduce(session: AsyncSession, run_id: uuid.UUID) -> Reproduction:
    run = await get_run(session, run_id)
    if run.status is not RunStatus.COMPLETED:
        raise ValidationError("Only a completed run can be reproduced.")
    inputs = await _inputs(session, run)
    if inputs.pinned is None:
        raise ValidationError(
            "This run was not pinned to a dataset version, so there is no fixed input to "
            "reproduce it from."
        )

    stored = (
        await session.execute(
            select(ForecastPoint.forecast, ForecastPoint.lower_bound, ForecastPoint.upper_bound)
            .where(
                ForecastPoint.run_id == run.id,
                ForecastPoint.series_id.is_(None),
                ForecastPoint.kind == PointKind.FORECAST,
            )
            .order_by(ForecastPoint.period)
        )
    ).all()
    output = await asyncio.to_thread(run_forecast, await _payload(run, inputs))
    recomputed = list(
        zip(output.point_forecast, output.lower_bound, output.upper_bound, strict=True)
    )

    difference = (
        max(
            (
                abs(again - before) / max(1.0, abs(before))
                for row, redone in zip(stored, recomputed, strict=True)
                for before, again in zip(row, redone, strict=True)
                if before is not None
            ),
            default=0.0,
        )
        if len(stored) == len(recomputed)
        else math.inf
    )
    return Reproduction(
        run_id=run.id,
        version=inputs.pinned.number,
        model=run.selected_model,
        reproduced_model=output.selected_model,
        periods=len(stored),
        max_difference=difference,
    )


async def execute_run(run_id: uuid.UUID) -> RunStatus:
    workspace_id = await _workspace_of(run_id)
    with in_workspace(workspace_id), log_context(run_id=run_id, workspace_id=workspace_id):
        attempt = await claim_attempt(run_id)
        if attempt is None:
            async with session_scope() as session:
                status = await session.scalar(
                    select(ForecastRun.status).where(ForecastRun.id == run_id)
                )
            logger.info("Forecast run %s is already %s; dropped this delivery.", run_id, status)
            return status or RunStatus.FAILED
        started = time.perf_counter()
        outcome = await run_attempt(attempt, _execute(run_id))
        await _log_outcome(run_id, outcome, time.perf_counter() - started)
        return outcome


async def _log_outcome(run_id: uuid.UUID, outcome: RunStatus, seconds: float) -> None:
    try:
        async with session_scope() as session:
            row = (
                await session.execute(
                    select(ForecastRun.stage, ForecastRun.error_message).where(
                        ForecastRun.id == run_id
                    )
                )
            ).first()
        stage, error = (row.stage, row.error_message) if row is not None else (None, None)
        run_log.log_finished(outcome.value, seconds, stage, error)
    except Exception:
        logger.warning("Could not log how forecast run %s ended", run_id, exc_info=True)


async def _execute(run_id: uuid.UUID) -> RunStatus:
    if not await checkpoint_progress(run_id, 0.10, "aggregating", "Aggregating the series..."):
        return RunStatus.FAILED

    async with session_scope() as session:
        run = await get_run_state(session, run_id)
        if not still_ours(run):
            return RunStatus.FAILED
        grouped = bool(run.group_by)
        inputs = await _inputs(session, run)

    payload = await _payload(run, inputs)
    run_log.log_started(run, payload)
    searching = time.perf_counter()

    try:
        output: ForecastOutput = await executors.run_for(
            run_id,
            job_runner.MODEL_SEARCH,
            _run_forecast_with_progress,
            payload,
            run_id,
            grouped,
            on_wait=_queued(run_id),
            on_start=_started(run_id),
        )
    except InsufficientDataError as exc:
        raise ForecastError(str(exc)) from exc
    run_log.log_model_search(output, time.perf_counter() - searching)

    if not await checkpoint_progress(
        run_id,
        0.58 if grouped else 0.90,
        "persisting",
        "Storing forecast results...",
    ):
        return RunStatus.FAILED

    async with session_scope() as session:
        run = await get_run_state(session, run_id)
        if not still_ours(run):
            return RunStatus.FAILED
        await _persist_output(session, run, output)
        overrides = RunOverrides.from_stored(run.options)

    if not await checkpoint_progress(
        run_id,
        0.62 if grouped else 0.96,
        "generating_insights",
        "Generating insights...",
    ):
        return RunStatus.FAILED

    async with session_scope() as session:
        run = await get_run_state(session, run_id)
        if not still_ours(run):
            return RunStatus.FAILED
        await _persist_insights(
            session,
            run,
            output,
            llm_config=overrides.llm_config(),
        )

    if grouped:
        from app.services import series_service

        return await series_service.forecast_series(run_id)

    completed = await complete_run(run_id)
    return RunStatus.COMPLETED if completed else RunStatus.FAILED


def _waiting_message(ahead: int | None) -> str:
    workers = max(1, settings.forecast_workers)
    plural = "" if workers == 1 else "s"
    if not ahead:
        return f"Waiting for one of {workers} model worker{plural} to come free — next in line."
    piece = "run" if ahead == 1 else "pieces of work"
    return (
        f"Waiting for one of {workers} model worker{plural} to come free — "
        f"{ahead} {piece} ahead."
    )


def announce_wait(run_id: uuid.UUID, ahead: int, workers: int) -> None:
    del workers
    _publish(run_id, RunStatus.RUNNING, 0.22, "waiting", _waiting_message(ahead), queue_ahead=ahead)


job_runner.announce_wait = announce_wait


def _queued(run_id: uuid.UUID) -> Callable[[int], Awaitable[None]]:
    async def announce(ahead: int) -> None:
        await checkpoint_progress(
            run_id, 0.22, "waiting", _waiting_message(ahead), queue_ahead=ahead
        )

    return announce


def _started(run_id: uuid.UUID) -> Callable[[], Awaitable[None]]:
    async def announce() -> None:
        await checkpoint_progress(run_id, 0.30, "backtesting", "Backtesting candidate models...")

    return announce


async def checkpoint_progress(
    run_id: uuid.UUID,
    progress: float,
    stage: str,
    message: str,
    queue_ahead: int | None = None,
) -> bool:
    now = utcnow()
    values: dict[str, object] = {
        "status": RunStatus.RUNNING,
        "progress": progress,
        "stage": stage,
        "updated_at": now,
        "heartbeat_at": now,
    }
    if stage == "aggregating":
        values["started_at"] = now

    async with session_scope() as session:
        result = await session.execute(
            update(ForecastRun)
            .where(
                ForecastRun.id == run_id,
                ForecastRun.status.in_((RunStatus.PENDING, RunStatus.RUNNING)),
                *_fence(run_id),
            )
            .values(**values)
            .returning(ForecastRun.id)
        )
        accepted = result.first() is not None

    if accepted:
        _publish(run_id, RunStatus.RUNNING, progress, stage, message, queue_ahead=queue_ahead)
    return accepted


def _run_forecast_with_progress(
    payload: ForecastInput, run_id: uuid.UUID, grouped: bool
) -> ForecastOutput:
    def report(stage: str, done: float, total: int, message: str) -> None:
        if stage == "backtesting":
            start, end = (0.30, 0.52) if grouped else (0.30, 0.76)
            progress = start + (end - start) * (done / total if total else 1.0)
        elif stage == "fitting":
            start, end = (0.53, 0.56) if grouped else (0.78, 0.86)
            progress = start + (end - start) * (done / total if total else 1.0)
        else:
            start, end = (0.565, 0.575) if grouped else (0.87, 0.89)
            progress = start + (end - start) * (done / total if total else 1.0)
        _publish(run_id, RunStatus.RUNNING, progress, stage, message)

    return run_forecast(payload, report)


def _publish(
    run_id: uuid.UUID,
    status: RunStatus,
    progress: float,
    stage: str,
    message: str,
    queue_ahead: int | None = None,
) -> None:
    publish_progress(
        ProgressEvent(
            run_id=run_id,
            status=status,
            progress=progress,
            stage=stage,
            message=message,
            queue_ahead=queue_ahead,
        )
    )
