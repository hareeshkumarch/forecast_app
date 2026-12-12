from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator
from typing_extensions import Self  # noqa: UP035

from app.core.config import MAX_COVARIATES, MAX_GROUPING_DEPTH
from app.datasets.profiler import natural_aggregation
from app.datasets.queries import DEFAULT_MAX_SERIES
from app.forecasting.frequency import LONGEST_HORIZON, horizon_limit
from app.models.enums import (
    ColumnKind,
    ColumnRole,
    DatasetStatus,
    ForecastFrequency,
    GapFill,
    IssueSeverity,
    MeasureAggregation,
)
from app.schemas.common import Identifier, NonNegativeInt, ORMModel, StrictModel

Horizon = Annotated[int, Field(ge=1, le=LONGEST_HORIZON)]


class DatasetColumnRead(ORMModel):
    id: uuid.UUID
    name: str
    position: NonNegativeInt
    kind: ColumnKind
    role: ColumnRole
    dtype: str
    null_count: NonNegativeInt
    distinct_count: NonNegativeInt
    min_value: str | None
    max_value: str | None
    mean_value: float | None
    sample_values: list[object]
    is_date_candidate: bool
    is_target_candidate: bool
    parsed_as: str | None = None

    @computed_field
    @property
    def suggested_aggregation(self) -> MeasureAggregation | None:
        return natural_aggregation(self.name) if self.kind is ColumnKind.NUMERIC else None


class RunDefaultsRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: str
    group_by: list[str] = Field(default_factory=list)
    drivers: list[str] = Field(default_factory=list)
    aggregation: MeasureAggregation | None = None


class DatasetRead(ORMModel):
    id: uuid.UUID
    name: str
    original_filename: str | None
    source_kind: str
    connector_id: uuid.UUID | None
    status: DatasetStatus
    file_size_bytes: NonNegativeInt
    row_count: NonNegativeInt
    column_count: NonNegativeInt
    missing_value_count: NonNegativeInt
    date_range_start: date | None
    date_range_end: date | None
    time_column: str | None
    target_column: str | None
    frequency: ForecastFrequency | None
    horizon: Horizon | None
    error_message: str | None
    run_defaults: RunDefaultsRead | None = None
    created_at: datetime
    updated_at: datetime


class DatasetPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: NonNegativeInt
    limit: NonNegativeInt
    offset: NonNegativeInt
    sort: str
    ready: NonNegativeInt
    row_count: NonNegativeInt
    file_size_bytes: NonNegativeInt
    rows: list[DatasetRead]


class DatasetDetail(DatasetRead):
    columns: list[DatasetColumnRead] = Field(default_factory=list)
    intake: dict = Field(default_factory=dict)


class ColumnSuggestion(BaseModel):
    name: str
    kind: ColumnKind
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str


class DatasetProfile(BaseModel):
    dataset_id: uuid.UUID
    row_count: int
    column_count: int
    missing_value_count: int
    missing_value_pct: float
    date_range_start: date | None
    date_range_end: date | None
    detected_frequency: ForecastFrequency | None
    columns: list[DatasetColumnRead]
    time_column_suggestions: list[ColumnSuggestion]
    target_column_suggestions: list[ColumnSuggestion]
    dimension_suggestions: list[ColumnSuggestion]
    preview_rows: list[dict] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @computed_field
    @property
    def max_series(self) -> int:
        return DEFAULT_MAX_SERIES


class DatasetConfigureRequest(StrictModel):
    time_column: Identifier
    target_column: Identifier
    frequency: ForecastFrequency
    horizon: Horizon
    name: Identifier | None = None

    @model_validator(mode="after")
    def _time_and_target_differ(self) -> Self:
        if self.time_column == self.target_column:
            raise ValueError("The time column and the forecast target must be different columns.")
        return self

    @model_validator(mode="after")
    def _horizon_fits_the_frequency(self) -> Self:
        limit = horizon_limit(self.frequency)
        if self.horizon > limit:
            raise ValueError(
                f"A {self.horizon}-period horizon is past the limit for {self.frequency.value} "
                f"data: at most {limit} periods can be forecast."
            )
        return self


class DatasetUploadResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset: DatasetDetail
    profile: DatasetProfile

    @computed_field
    @property
    def ready_to_forecast(self) -> bool:
        return bool(self.dataset.time_column and self.dataset.target_column)

    @computed_field
    @property
    def questions(self) -> list[dict]:
        asked = self.dataset.intake.get("questions", [])
        return list(asked) if isinstance(asked, list) else []

    @computed_field
    @property
    def needs_confirmation(self) -> bool:
        return bool(self.questions)


class QualityIssueRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: Identifier
    severity: IssueSeverity
    message: str
    remedy: str
    count: NonNegativeInt


class GroupingPreviewRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    columns: list[Identifier]
    series_count: NonNegativeInt
    series_limit: Annotated[int, Field(ge=1, le=DEFAULT_MAX_SERIES)]
    own_models: NonNegativeInt
    pooled_series: NonNegativeInt
    admission: Literal["inline", "queue", "refuse"]
    message: str


class DataQualityResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: uuid.UUID
    time_column: Identifier
    target_column: Identifier
    frequency: ForecastFrequency
    aggregation: MeasureAggregation
    gap_fill: GapFill

    rows_scanned: NonNegativeInt
    rows_usable: NonNegativeInt
    periods_present: NonNegativeInt
    periods_expected: NonNegativeInt
    coverage: Annotated[float, Field(ge=0.0, le=1.0)]
    gap_count: NonNegativeInt
    longest_gap: NonNegativeInt
    duplicate_rows: NonNegativeInt
    partial_periods: NonNegativeInt
    outlier_periods: NonNegativeInt
    negative_periods: NonNegativeInt
    zero_periods: NonNegativeInt
    constant_target: bool
    range_start: date | None
    range_end: date | None
    fill_applied: GapFill
    blocked: bool
    issues: list[QualityIssueRead] = Field(default_factory=list)
    grouping: GroupingPreviewRead | None = None

    @computed_field
    @property
    def severity(self) -> IssueSeverity:
        if any(issue.severity is IssueSeverity.SEVERE for issue in self.issues):
            return IssueSeverity.SEVERE
        if any(issue.severity is IssueSeverity.WARNING for issue in self.issues):
            return IssueSeverity.WARNING
        return IssueSeverity.INFO


class RoleCandidateRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    column: str
    role: str
    confidence: Annotated[float, Field(ge=0.0, le=1.0)]
    evidence: str


class MappingWarningRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: Identifier
    message: str
    columns: list[str] = Field(default_factory=list)


class MappingProposalRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: uuid.UUID
    fingerprint: str
    source: str
    layout: str

    date_col: str | None
    target_col: str | None
    series_keys: list[str] = Field(default_factory=list)
    covariates: list[str] = Field(default_factory=list)
    frequency: ForecastFrequency | None
    aggregation: MeasureAggregation | None
    hierarchy: list[str] = Field(default_factory=list)

    confidence: Annotated[float, Field(ge=0.0, le=1.0)]
    needs_confirmation: bool
    requires_aggregation_choice: bool
    series_count: NonNegativeInt
    warnings: list[MappingWarningRead] = Field(default_factory=list)
    candidates: dict[str, list[RoleCandidateRead]] = Field(default_factory=dict)


class MappingAcceptRequest(StrictModel):
    date_col: Identifier
    target_col: Identifier
    series_keys: list[Identifier] = Field(default_factory=list, max_length=MAX_GROUPING_DEPTH)
    covariates: list[Identifier] = Field(default_factory=list, max_length=MAX_COVARIATES)
    frequency: ForecastFrequency | None = None
    aggregation: MeasureAggregation | None = None

    @model_validator(mode="after")
    def _roles_do_not_overlap(self) -> Self:
        if self.date_col == self.target_col:
            raise ValueError("The date column and the forecast target must be different columns.")
        if {self.date_col, self.target_col} & set(self.series_keys):
            raise ValueError("The date column and the forecast target cannot also be series keys.")
        if len(set(self.series_keys)) != len(self.series_keys):
            raise ValueError("The series keys list the same column twice.")
        if len(set(self.covariates)) != len(self.covariates):
            raise ValueError("The covariates list the same column twice.")
        claimed = {self.date_col, self.target_col, *self.series_keys}
        if claimed & set(self.covariates):
            raise ValueError("A column cannot be a covariate and a key or role column at once.")
        return self


class CoverageRowRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    series_id: str
    observations: NonNegativeInt
    gaps: NonNegativeInt
    zeros: NonNegativeInt
    status: str
    route: str
    values: list[float | None] = Field(default_factory=list)


class CoverageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: uuid.UUID
    frequency: ForecastFrequency
    periods: list[datetime | date] = Field(default_factory=list)
    rows: list[CoverageRowRead] = Field(default_factory=list)
    series_total: NonNegativeInt
    series_shown: NonNegativeInt
    periods_total: NonNegativeInt
    required_history: NonNegativeInt
    series_truncated: bool
    periods_truncated: bool
