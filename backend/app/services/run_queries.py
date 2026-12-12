from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.errors import NotFoundError
from app.models.entities import (
    Dataset,
    ForecastRun,
)
from app.models.enums import (
    RunStatus,
)

RUN_STATES: dict[str, tuple[RunStatus, ...]] = {
    "completed": (RunStatus.COMPLETED,),
    "active": (RunStatus.PENDING, RunStatus.RUNNING),
    "failed": (RunStatus.FAILED,),
}


RUN_SORTS: dict[str, Any] = {
    "newest": ForecastRun.created_at.desc(),
    "oldest": ForecastRun.created_at.asc(),
    "name": ForecastRun.name.asc(),
    "series": ForecastRun.series_count.desc(),
}


DEFAULT_RUN_SORT = "newest"


MAX_RUN_PAGE = settings.api_max_page_size


@dataclass(slots=True)
class RunPage:
    rows: list[ForecastRun]
    total: int
    counts: dict[str, int]


def _run_search(term: str) -> Any:
    like = f"%{term.strip().lower()}%"
    return or_(
        func.lower(ForecastRun.name).like(like),
        func.lower(ForecastRun.target_column).like(like),
        func.lower(func.coalesce(ForecastRun.selected_model, "")).like(like),
        func.lower(func.coalesce(ForecastRun.region_column, "")).like(like),
        func.lower(func.coalesce(ForecastRun.category_column, "")).like(like),
        func.lower(cast(ForecastRun.frequency, String)).like(like),
        func.lower(cast(ForecastRun.group_by, String)).like(like),
    )


async def list_runs(
    session: AsyncSession,
    *,
    search: str | None = None,
    state: str | None = None,
    sort: str = DEFAULT_RUN_SORT,
    limit: int = 50,
    offset: int = 0,
) -> RunPage:
    narrowing = [_run_search(search)] if search and search.strip() else []

    grouped = await session.execute(
        select(ForecastRun.status, func.count()).where(*narrowing).group_by(ForecastRun.status)
    )
    by_status = {status: int(count) for status, count in grouped}
    counts = {
        "all": sum(by_status.values()),
        **{
            name: sum(by_status.get(status, 0) for status in states)
            for name, states in RUN_STATES.items()
        },
    }

    where = list(narrowing)
    if state in RUN_STATES:
        where.append(ForecastRun.status.in_(RUN_STATES[state]))

    total = counts["all"] if state not in RUN_STATES else counts[state]

    result = await session.execute(
        select(ForecastRun)
        .where(*where)
        .order_by(RUN_SORTS.get(sort, RUN_SORTS[DEFAULT_RUN_SORT]), ForecastRun.id.desc())
        .limit(max(1, min(limit, settings.api_max_page_size)))
        .offset(max(0, offset))
    )

    return RunPage(rows=list(result.scalars().all()), total=total, counts=counts)


async def get_run(session: AsyncSession, run_id: uuid.UUID) -> ForecastRun:
    result = await session.execute(
        select(ForecastRun)
        .options(selectinload(ForecastRun.candidates), selectinload(ForecastRun.metrics))
        .where(ForecastRun.id == run_id)
    )
    run = result.scalar_one_or_none()
    if run is None:
        raise NotFoundError(f"No forecast run with id {run_id}.")
    return run


async def get_run_state(session: AsyncSession, run_id: uuid.UUID) -> ForecastRun:
    run = await session.get(ForecastRun, run_id)
    if run is None:
        raise NotFoundError(f"No forecast run with id {run_id}.")
    return run


async def latest_completed_run(
    session: AsyncSession, *, dashboard: bool = False
) -> ForecastRun | None:
    query = select(ForecastRun).where(ForecastRun.status == RunStatus.COMPLETED)
    if dashboard:
        has_real_data = (
            select(Dataset.id).where(Dataset.source_kind != "sample").correlate(None).exists()
        )
        query = query.join(Dataset, Dataset.id == ForecastRun.dataset_id).where(
            or_(Dataset.source_kind != "sample", ~has_real_data)
        )
    result = await session.execute(
        query.order_by(
            ForecastRun.completed_at.desc().nullslast(), ForecastRun.created_at.desc()
        ).limit(1)
    )
    return result.scalar_one_or_none()


async def resolve_run(session: AsyncSession, run_id: uuid.UUID | None) -> ForecastRun | None:
    if run_id is not None:
        return await get_run(session, run_id)
    return await latest_completed_run(session, dashboard=True)


async def run_for_idempotency_key(
    session: AsyncSession, idempotency_key: str | None
) -> ForecastRun | None:
    if not idempotency_key:
        return None
    result = await session.execute(
        select(ForecastRun).where(ForecastRun.idempotency_key == idempotency_key).limit(1)
    )
    return result.scalar_one_or_none()
