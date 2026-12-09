from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from app.schemas.common import ORMModel


class DataAuditRead(ORMModel):
    id: uuid.UUID
    at: datetime
    workspace: str
    actor_email: str | None
    resource_type: str
    resource_id: str | None
    resource_name: str | None
    action: str
    outcome: Literal["succeeded", "refused", "failed"]
    status_code: int | None
    request_id: str | None
    detail: dict[str, Any] | None


class DataAuditPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace: str
    total: int
    limit: int
    offset: int
    resource_types: list[str]
    rows: list[DataAuditRead]
