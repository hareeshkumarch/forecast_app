from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError, ValidationError
from app.models.entities import ForecastBatch, ForecastRun
from app.models.enums import MeasureAggregation, RunStatus
from app.services import dataset_service, forecast_service

MAX_BATCH_PAGE = 50


@dataclass(slots=True)
class MeasureState:
    target_column: str
    aggregation: MeasureAggregation | None
    unit: str | None
    attempts: int
    run: ForecastRun | None


@dataclass(slots=True)
class BatchState:
    batch: ForecastBatch
    measures: list[MeasureState]


async def create_batch(
    session: AsyncSession,
    *,
    dataset_id: uuid.UUID,
    name: str | None,
    measures: list[dict[str, Any]],
    created_by_user_id: uuid.UUID | None = None,
    **shared: Any,
) -> tuple[ForecastBatch, list[ForecastRun]]:
    dataset = await dataset_service.get_dataset(session, dataset_id)
    batch = ForecastBatch(
        dataset_id=dataset.id,
        created_by_user_id=created_by_user_id,
        name=(name or f"{dataset.name} batch")[:200],
        measures=measures,
    )
    session.add(batch)
    await session.flush()

    runs: list[ForecastRun] = []
    for measure in measures:
        target = str(measure["target_column"])
        aggregation = measure.get("aggregation")
        try:
            run = await forecast_service.create_run(
                session,
                created_by_user_id=created_by_user_id,
                dataset_id=dataset.id,
                name=f"{batch.name} · {target}"[:200],
                target_column=target,
                aggregation=MeasureAggregation(aggregation) if aggregation else None,
                unit=measure.get("unit"),
                batch_id=batch.id,
                **shared,
            )
        except ValidationError as error:
            raise ValidationError(
                f"{target}: {error.message}", detail={**error.detail, "measure": target}
            ) from error
        runs.append(run)
    return batch, runs


async def get_batch(session: AsyncSession, batch_id: uuid.UUID) -> BatchState:
    batch = await session.get(ForecastBatch, batch_id)
    if batch is None:
        raise NotFoundError(f"No forecast batch with id {batch_id}.")
    return (await _states(session, [batch]))[0]


async def list_batches(
    session: AsyncSession, *, dataset_id: uuid.UUID | None = None, limit: int = MAX_BATCH_PAGE
) -> list[BatchState]:
    query = select(ForecastBatch).order_by(ForecastBatch.created_at.desc()).limit(limit)
    if dataset_id is not None:
        query = query.where(ForecastBatch.dataset_id == dataset_id)
    return await _states(session, list(await session.scalars(query)))


async def retry_failed(session: AsyncSession, batch_id: uuid.UUID) -> list[ForecastRun]:
    state = await get_batch(session, batch_id)
    failed = [
        measure.run
        for measure in state.measures
        if measure.run is not None and measure.run.status is RunStatus.FAILED
    ]
    if not failed:
        raise ValidationError("No measure in this batch has failed, so there is nothing to retry.")
    return [await forecast_service.retry_run(session, run.id) for run in failed]


async def _states(session: AsyncSession, batches: list[ForecastBatch]) -> list[BatchState]:
    if not batches:
        return []

    runs = await session.scalars(
        select(ForecastRun)
        .where(ForecastRun.batch_id.in_([batch.id for batch in batches]))
        .order_by(ForecastRun.created_at, ForecastRun.id)
    )
    attempts: dict[tuple[uuid.UUID, str], list[ForecastRun]] = defaultdict(list)
    for run in runs:
        if run.batch_id is not None:
            attempts[(run.batch_id, run.target_column)].append(run)

    states: list[BatchState] = []
    for batch in batches:
        measures: list[MeasureState] = []
        for measure in batch.measures or []:
            target = str(measure["target_column"])
            tried = attempts.get((batch.id, target), [])
            latest = tried[-1] if tried else None
            requested = measure.get("aggregation")
            measures.append(
                MeasureState(
                    target_column=target,
                    aggregation=latest.aggregation
                    if latest is not None
                    else MeasureAggregation(requested)
                    if requested
                    else None,
                    unit=measure.get("unit"),
                    attempts=len(tried),
                    run=latest,
                )
            )
        states.append(BatchState(batch=batch, measures=measures))
    return states
