from __future__ import annotations

import uuid

from fastapi import APIRouter, Query, Request, status

from app.api.deps import CurrentUser, SessionDep
from app.schemas.forecast import (
    BatchMeasureRead,
    ForecastBatchPage,
    ForecastBatchRead,
    ForecastBatchRequest,
    ForecastRunRead,
)
from app.services import audit_service, batch_service, forecast_service, user_service
from app.services.job_runner import scheduler

router = APIRouter(prefix="/forecast-batches", tags=["forecasts"])


def _read(state: batch_service.BatchState) -> ForecastBatchRead:
    return ForecastBatchRead(
        id=state.batch.id,
        dataset_id=state.batch.dataset_id,
        name=state.batch.name,
        created_at=state.batch.created_at,
        measures=[
            BatchMeasureRead(
                target_column=measure.target_column,
                aggregation=measure.aggregation,
                unit=measure.unit,
                attempts=measure.attempts,
                run=None if measure.run is None else ForecastRunRead.model_validate(measure.run),
                queue_ahead=None if measure.run is None else scheduler.position_of(measure.run.id),
            )
            for measure in state.measures
        ],
    )


@router.post(
    "",
    response_model=ForecastBatchRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Forecast several measures of one dataset with shared settings",
    description=(
        "Starts one run per measure, each with its own aggregation and unit and every other "
        "setting shared. Each run is an ordinary run: scored, exported and retried on its own. "
        "If any measure is refused, none of the runs is started."
    ),
)
@audit_service.audited("forecast_batch", "start")
async def start_batch(
    payload: ForecastBatchRequest, session: SessionDep, user: CurrentUser, request: Request
) -> ForecastBatchRead:
    audit_service.note(
        request,
        name=payload.name,
        dataset_id=payload.dataset_id,
        measures=[measure.target_column for measure in payload.measures],
    )
    batch, runs = await batch_service.create_batch(
        session,
        dataset_id=payload.dataset_id,
        name=payload.name,
        measures=[measure.model_dump(mode="json") for measure in payload.measures],
        created_by_user_id=await user_service.owner_id(session, user),
        **payload.shared_settings(),
    )
    audit_service.note(
        request, resource_id=batch.id, name=batch.name, runs=[run.id for run in runs]
    )
    await session.commit()
    for run in runs:
        await forecast_service.dispatch_run(session, run)
    return _read(await batch_service.get_batch(session, batch.id))


@router.get("", response_model=ForecastBatchPage, summary="Recent forecast batches")
async def list_batches(
    session: SessionDep,
    dataset_id: uuid.UUID | None = None,
    limit: int = Query(default=20, ge=1, le=batch_service.MAX_BATCH_PAGE),
) -> ForecastBatchPage:
    states = await batch_service.list_batches(session, dataset_id=dataset_id, limit=limit)
    return ForecastBatchPage(rows=[_read(state) for state in states])


@router.get("/{batch_id}", response_model=ForecastBatchRead, summary="Get a forecast batch")
async def get_batch(batch_id: uuid.UUID, session: SessionDep) -> ForecastBatchRead:
    return _read(await batch_service.get_batch(session, batch_id))


@router.post(
    "/{batch_id}/retry",
    response_model=ForecastBatchRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Retry the measures of a batch whose latest run failed",
)
@audit_service.audited("forecast_batch", "retry", key="batch_id")
async def retry_batch(
    batch_id: uuid.UUID, session: SessionDep, request: Request
) -> ForecastBatchRead:
    runs = await batch_service.retry_failed(session, batch_id)
    audit_service.note(request, retried=[run.target_column for run in runs])
    await session.commit()
    for run in runs:
        await forecast_service.dispatch_run(session, run)
    return _read(await batch_service.get_batch(session, batch_id))
