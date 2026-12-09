from __future__ import annotations

import uuid

from fastapi import APIRouter, Query, Request, Response, status

from app.api.deps import CurrentUser, SessionDep
from app.schemas.automation import ForecastPlanCreate, ForecastPlanRead, ForecastPlanUpdate
from app.schemas.forecast import ForecastRunRead
from app.services import audit_service, forecast_service, plan_service, user_service

router = APIRouter(prefix="/forecast-plans", tags=["forecasts"])


def _read(state: plan_service.PlanState) -> ForecastPlanRead:
    plan = state.plan
    return ForecastPlanRead(
        id=plan.id,
        dataset_id=plan.dataset_id,
        name=plan.name,
        settings=plan_service.visible_settings(plan),
        interval_minutes=plan.interval_minutes,
        on_new_data=plan.on_new_data,
        enabled=plan.enabled,
        next_run_at=plan.next_run_at,
        last_error=plan.last_error,
        last_error_at=plan.last_error_at,
        created_at=plan.created_at,
        runs=[ForecastRunRead.model_validate(run) for run in state.runs],
    )


@router.get("", response_model=list[ForecastPlanRead], summary="List forecast plans")
async def list_plans(
    session: SessionDep, dataset_id: uuid.UUID | None = Query(default=None)
) -> list[ForecastPlanRead]:
    return [_read(state) for state in await plan_service.list_plans(session, dataset_id=dataset_id)]


@router.post(
    "",
    response_model=ForecastPlanRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Save a forecast to repeat on a schedule or when its data changes",
    description=(
        "Starts the first run straight away, which also checks the settings: if that run is "
        "refused, no plan is saved."
    ),
)
@audit_service.audited("forecast_plan", "create")
async def create_plan(
    payload: ForecastPlanCreate, session: SessionDep, user: CurrentUser, request: Request
) -> ForecastPlanRead:
    plan, run = await plan_service.create_plan(
        session,
        payload.run,
        name=payload.name,
        interval_minutes=payload.interval_minutes,
        on_new_data=payload.on_new_data,
        created_by_user_id=await user_service.owner_id(session, user),
    )
    audit_service.note(
        request,
        resource_id=plan.id,
        name=plan.name,
        dataset_id=plan.dataset_id,
        interval_minutes=plan.interval_minutes,
        on_new_data=plan.on_new_data,
        run=run.id,
    )
    await session.commit()
    await forecast_service.dispatch_run(session, run)
    return _read(await plan_service.get_state(session, plan.id))


@router.get("/{plan_id}", response_model=ForecastPlanRead, summary="Get a forecast plan")
async def get_plan(plan_id: uuid.UUID, session: SessionDep) -> ForecastPlanRead:
    return _read(await plan_service.get_state(session, plan_id))


@router.patch("/{plan_id}", response_model=ForecastPlanRead, summary="Change a forecast plan")
@audit_service.audited("forecast_plan", "update", key="plan_id")
async def update_plan(
    plan_id: uuid.UUID, payload: ForecastPlanUpdate, session: SessionDep, request: Request
) -> ForecastPlanRead:
    changes = payload.model_dump(exclude_unset=True)
    plan = await plan_service.update_plan(session, plan_id, changes)
    audit_service.note(request, name=plan.name, **changes)
    return _read(await plan_service.get_state(session, plan_id))


@router.post(
    "/{plan_id}/run",
    response_model=ForecastRunRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Run a forecast plan now",
)
@audit_service.audited("forecast_plan", "run", key="plan_id")
async def run_plan(plan_id: uuid.UUID, session: SessionDep, request: Request) -> ForecastRunRead:
    run = await plan_service.run_plan(session, plan_id)
    audit_service.note(request, run=run.id)
    await session.commit()
    await forecast_service.dispatch_run(session, run)
    return ForecastRunRead.model_validate(run)


@router.delete(
    "/{plan_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Delete a forecast plan (its runs stay)",
)
@audit_service.audited("forecast_plan", "delete", key="plan_id")
async def delete_plan(plan_id: uuid.UUID, session: SessionDep, request: Request) -> Response:
    plan = await plan_service.delete_plan(session, plan_id)
    audit_service.note(request, name=plan.name)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
