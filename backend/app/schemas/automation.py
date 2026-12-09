from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.models.enums import AlertKind, AlertSeverity
from app.schemas.common import ORMModel, StrictModel
from app.schemas.forecast import ForecastRunRead, ForecastRunRequest

PlanName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
PlanInterval = Annotated[int, Field(ge=15, le=525_600)]


class ForecastPlanCreate(StrictModel):
    name: PlanName
    run: ForecastRunRequest
    interval_minutes: PlanInterval | None = None
    on_new_data: bool = False


class ForecastPlanUpdate(StrictModel):
    name: PlanName | None = None
    interval_minutes: PlanInterval | None = None
    on_new_data: bool | None = None
    enabled: bool | None = None


class ForecastPlanRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    dataset_id: uuid.UUID
    name: str
    settings: dict[str, Any]
    interval_minutes: int | None
    on_new_data: bool
    enabled: bool
    next_run_at: datetime | None
    last_error: str | None
    last_error_at: datetime | None
    created_at: datetime
    runs: list[ForecastRunRead]


class AlertRead(ORMModel):
    id: uuid.UUID
    kind: AlertKind
    severity: AlertSeverity
    subject_type: str
    subject_id: uuid.UUID
    title: str
    message: str
    run_id: uuid.UUID | None
    occurrences: int
    first_seen_at: datetime
    last_seen_at: datetime
    acknowledged_at: datetime | None
    resolved_at: datetime | None
