from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict

from app.models.enums import ActualsCheck, ForecastFrequency, MeasureAggregation
from app.schemas.common import NonNegativeInt, ORMModel

if TYPE_CHECKING:
    from app.services.lineage_service import FeedCoverage, Lineage, VersionRef


class DatasetVersionRead(ORMModel):
    id: uuid.UUID
    dataset_id: uuid.UUID
    number: int
    content_sha256: str
    config_sha256: str
    config: dict[str, Any]
    row_count: NonNegativeInt
    date_range_start: date | None
    date_range_end: date | None
    created_at: datetime


class VersionRefRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    dataset_id: uuid.UUID
    dataset_name: str
    number: int
    content_sha256: str
    config_sha256: str
    row_count: NonNegativeInt
    date_range_start: date | None
    date_range_end: date | None
    created_at: datetime
    reference: str

    @classmethod
    def of(cls, ref: VersionRef | None) -> VersionRefRead | None:
        if ref is None:
            return None
        version = ref.version
        return cls(
            id=version.id,
            dataset_id=version.dataset_id,
            dataset_name=ref.dataset_name,
            number=version.number,
            content_sha256=version.content_sha256,
            config_sha256=version.config_sha256,
            row_count=version.row_count,
            date_range_start=version.date_range_start,
            date_range_end=version.date_range_end,
            created_at=version.created_at,
            reference=ref.reference,
        )


class ActualsFeedRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    dataset_id: uuid.UUID
    name: str
    time_column: str
    target_column: str
    frequency: ForecastFrequency
    aggregation: MeasureAggregation
    first_period: date | None
    last_period: date | None
    periods: NonNegativeInt
    series: NonNegativeInt
    readings: NonNegativeInt
    revised: NonNegativeInt
    last_revised_at: datetime | None
    sources: NonNegativeInt

    @classmethod
    def of(cls, coverage: FeedCoverage | None) -> ActualsFeedRead | None:
        if coverage is None:
            return None
        feed = coverage.feed
        return cls(
            id=feed.id,
            dataset_id=feed.dataset_id,
            name=feed.name,
            time_column=feed.time_column,
            target_column=feed.target_column,
            frequency=feed.frequency,
            aggregation=feed.aggregation,
            first_period=coverage.first_period,
            last_period=coverage.last_period,
            periods=coverage.periods,
            series=coverage.series,
            readings=coverage.readings,
            revised=coverage.revised,
            last_revised_at=coverage.last_revised_at,
            sources=coverage.sources,
        )


class LineageRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trained_on: VersionRefRead | None
    actuals: ActualsFeedRead | None
    scored_against: VersionRefRead | None
    check: ActualsCheck | None

    @classmethod
    def of(cls, lineage: Lineage | None) -> LineageRead | None:
        if lineage is None:
            return None
        return cls(
            trained_on=VersionRefRead.of(lineage.trained_on),
            actuals=ActualsFeedRead.of(lineage.actuals),
            scored_against=VersionRefRead.of(lineage.scored_against),
            check=lineage.check,
        )
