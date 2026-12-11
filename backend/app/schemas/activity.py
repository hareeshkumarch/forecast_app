from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.models.enums import AccessRole, AccessStatus, PlanTrigger, RunStatus
from app.schemas.common import ORMModel


class RunActivity(BaseModel):
    id: uuid.UUID
    name: str
    status: RunStatus
    stage: str
    progress: float
    workspace: str
    dataset: str
    started_by: str | None
    trigger: PlanTrigger | None
    attempt: int
    created_at: datetime
    started_at: datetime | None
    heartbeat_at: datetime | None
    completed_at: datetime | None
    stalled: bool
    error_message: str | None


class SyncActivity(BaseModel):
    id: uuid.UUID
    connector: str
    dataset: str
    workspace: str
    started_by: str | None
    running_since: datetime
    last_success_at: datetime | None
    consecutive_failures: int


class PersonActivity(BaseModel):
    id: uuid.UUID
    email: str
    name: str | None
    role: AccessRole
    status: AccessStatus
    last_seen_at: datetime
    online: bool


class ActivityRead(BaseModel):
    at: datetime
    running: list[RunActivity]
    recent: list[RunActivity]
    syncs: list[SyncActivity]
    people: list[PersonActivity]


class LogEntryRead(ORMModel):
    id: int
    at: datetime
    level: str
    logger: str
    request_id: str
    message: str
    exception: str | None


class LogPage(BaseModel):
    capacity: int
    entries: list[LogEntryRead]
