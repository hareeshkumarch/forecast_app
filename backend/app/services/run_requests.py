from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import budget
from app.core.config import MAX_GROUPING_DEPTH
from app.core.errors import ValidationError
from app.datasets import quality, queries
from app.datasets.profiler import natural_aggregation
from app.forecasting.engine import (
    RECONCILABLE_AGGREGATIONS,
)
from app.forecasting.frequency import horizon_limit
from app.models.entities import (
    Dataset,
)
from app.models.enums import (
    ColumnKind,
    DriverKind,
    ForecastFrequency,
    MeasureAggregation,
    ModelKind,
)
from app.services import (
    dataset_service,
    driver_service,
)


def _saved_aggregation(dataset: Dataset, target: str) -> MeasureAggregation | None:
    saved = dataset.run_defaults or {}
    if saved.get("target") != target or not saved.get("aggregation"):
        return None
    return MeasureAggregation(saved["aggregation"])


def _validated_aggregation(requested: MeasureAggregation | None, target: str) -> MeasureAggregation:
    return requested if requested is not None else natural_aggregation(target)


def _require_combinable(
    aggregation: MeasureAggregation,
    grain: list[str],
    region_column: str | None,
    category_column: str | None,
) -> None:
    if aggregation in RECONCILABLE_AGGREGATIONS:
        return
    split_by = [*grain, *(column for column in (region_column, category_column) if column)]
    if split_by:
        raise ValidationError(
            f"A {aggregation.value} cannot be split by {', '.join(repr(c) for c in split_by)}: "
            f"the {aggregation.value} of each group does not combine into the overall "
            f"{aggregation.value}, so the groups could not be made to agree with the total. "
            "Use sum or mean, or forecast without splitting.",
            detail={"aggregation": aggregation.value, "split_by": split_by},
        )


def _validated_drivers(driver_columns: list[str] | None, kinds: dict[str, ColumnKind]) -> None:
    if not driver_columns:
        return

    unknown = [name for name in driver_columns if name not in kinds]
    if unknown:
        raise ValidationError(
            f"{', '.join(repr(name) for name in unknown)} is not a column in this dataset "
            "(selected as a driver).",
            detail={"available_columns": sorted(kinds)},
        )

    not_numeric = [name for name in driver_columns if kinds[name] is not ColumnKind.NUMERIC]
    if not_numeric:
        raise ValidationError(
            f"{', '.join(repr(name) for name in not_numeric)} cannot be a driver: a driver "
            "has to hold numbers.",
            detail={
                "numeric_columns": sorted(
                    name for name, kind in kinds.items() if kind is ColumnKind.NUMERIC
                )
            },
        )


async def _validated_published(
    session: AsyncSession,
    dataset_id: uuid.UUID,
    known_future: list[str] | None,
    availability: str | None,
) -> None:
    if not known_future and not availability:
        return

    recorded = await driver_service.kinds(session, dataset_id)
    wanted = [
        *((name, DriverKind.KNOWN_FUTURE) for name in known_future or []),
        *([(availability, DriverKind.AVAILABILITY)] if availability else []),
    ]
    wrong = [
        f"'{name}' ({kind.value.replace('_', '-')})"
        for name, kind in wanted
        if recorded.get(name) is not kind
    ]
    if wrong:
        raise ValidationError(
            f"{', '.join(wrong)} has not been published to this dataset as that kind of driver.",
            detail={"published": {name: kind.value for name, kind in sorted(recorded.items())}},
        )


def _validated_models(candidate_models: list[str] | None) -> None:
    if not candidate_models:
        return

    known = {kind.value for kind in ModelKind}
    unknown = [name for name in candidate_models if str(name).lower() not in known]
    if unknown:
        raise ValidationError(
            f"{', '.join(repr(name) for name in unknown)} is not a model this engine can fit.",
            detail={"available_models": sorted(known)},
        )


MAX_HORIZON_SHARE = 0.5


def _validated_horizon(
    horizon: int, dataset: Dataset, frequency: ForecastFrequency, *, requested: bool
) -> int:
    if horizon <= 0:
        raise ValidationError("The forecast horizon has to be at least one period.")

    limit = horizon_limit(frequency)
    if horizon > limit:
        if requested:
            raise ValidationError(
                f"A {horizon}-period horizon is past the limit for {frequency.value} data: "
                f"at most {limit} periods can be forecast.",
                detail={"frequency": frequency.value, "horizon_limit": limit},
            )
        horizon = limit

    start, end = dataset.date_range_start, dataset.date_range_end
    if start is None or end is None:
        return horizon

    periods = len(quality.expected_periods(start, end, frequency))
    ceiling = int(periods * MAX_HORIZON_SHARE)
    if ceiling < 1 or horizon <= ceiling:
        return horizon

    if not requested:
        return max(1, ceiling)

    raise ValidationError(
        f"A {horizon}-period horizon is longer than this dataset can support: it holds "
        f"{periods} {frequency.value} periods, so at most {ceiling} can be forecast "
        "and measured.",
        detail={"periods_available": periods, "max_horizon": ceiling},
    )


async def _admission_for(dataset: Dataset, grain: list[str]) -> budget.AdmissionDecision:
    if not grain:
        return budget.admission(1)
    return budget.admission(
        await asyncio.to_thread(
            queries.distinct_series_count, Path(dataset.parquet_path or ""), grain
        )
    )


@dataclass(frozen=True, slots=True)
class GroupingPreview:
    columns: list[str]
    series_count: int
    series_limit: int
    admission: budget.Admission
    message: str

    @property
    def pooled_series(self) -> int:
        if self.series_count <= self.series_limit:
            return 0
        return self.series_count - (self.series_limit - 1)

    @property
    def own_models(self) -> int:
        return self.series_count - self.pooled_series


async def preview_grouping(
    session: AsyncSession,
    dataset_id: uuid.UUID,
    *,
    time_column: str,
    target_column: str,
    group_by: list[str],
    max_series: int | None,
) -> GroupingPreview | None:
    dataset = await dataset_service.get_dataset(session, dataset_id)
    available = {column.name for column in dataset.columns}
    grain = _validated_grain(group_by, available, time_column, target_column)
    if not grain:
        return None
    decision = await _admission_for(dataset, grain)
    return GroupingPreview(
        columns=grain,
        series_count=decision.series_count,
        series_limit=queries.series_limit(max_series),
        admission=decision.admission,
        message=decision.message,
    )


def _validated_grain(
    group_by: list[str] | None, available: set[str], time_column: str, target_column: str
) -> list[str]:
    if not group_by:
        return []

    grain = [column.strip() for column in group_by if column and column.strip()]

    unknown = [column for column in grain if column not in available]
    if unknown:
        raise ValidationError(
            f"{', '.join(repr(c) for c in unknown)} is not a column in this dataset "
            "(selected as a forecast grain).",
            detail={"available_columns": sorted(available)},
        )

    if len(set(grain)) != len(grain):
        raise ValidationError("The forecast grain lists the same column twice.")

    if len(grain) > MAX_GROUPING_DEPTH:
        raise ValidationError(
            f"A forecast can split by at most {MAX_GROUPING_DEPTH} columns, and "
            f"{len(grain)} were given. Choose which to keep.",
            detail={"columns": grain, "max_grouping_depth": MAX_GROUPING_DEPTH},
        )

    reserved = {column for column in grain if column in (time_column, target_column)}
    if reserved:
        raise ValidationError(
            f"{', '.join(repr(c) for c in sorted(reserved))} cannot be a forecast grain: "
            "it is already the time or target column."
        )

    return grain
