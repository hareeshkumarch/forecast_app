from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING, Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from app.core.config import MAX_GROUPING_DEPTH
from app.models.enums import DriverKind
from app.schemas.common import Identifier, NonNegativeInt, StrictModel

if TYPE_CHECKING:
    from app.services.driver_service import Recorded, Summary

MAX_DRIVER_VALUES = 50_000

SourceLabel = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
KeyValue = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]


class DriverValueIn(StrictModel):
    name: Identifier
    target_date: date
    value: float
    source: SourceLabel
    published_at: AwareDatetime
    series: Annotated[dict[Identifier, KeyValue], Field(max_length=MAX_GROUPING_DEPTH)] | None = (
        None
    )


class DriverUpload(StrictModel):
    kind: DriverKind
    values: Annotated[list[DriverValueIn], Field(min_length=1, max_length=MAX_DRIVER_VALUES)]


class DriverRecordedRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    added: NonNegativeInt
    unchanged: NonNegativeInt

    @classmethod
    def of(cls, recorded: Recorded) -> DriverRecordedRead:
        return cls(added=recorded.added, unchanged=recorded.unchanged)


class DriverSummaryRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    kind: DriverKind
    series: NonNegativeInt
    first_date: date
    last_date: date
    versions: NonNegativeInt
    latest_published_at: datetime
    sources: list[str]

    @classmethod
    def of(cls, summary: Summary) -> DriverSummaryRead:
        return cls(
            name=summary.name,
            kind=summary.kind,
            series=summary.series,
            first_date=summary.first_date,
            last_date=summary.last_date,
            versions=summary.versions,
            latest_published_at=summary.latest_published_at,
            sources=list(summary.sources),
        )
