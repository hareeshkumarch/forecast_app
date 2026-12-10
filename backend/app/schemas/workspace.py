from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.permissions import Permission
from app.schemas.common import EmailAddress, ORMModel, StrictModel

WorkspaceName = Annotated[str, Field(min_length=1, max_length=120)]


class WorkspaceRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    name: str
    created_at: datetime
    permissions: list[Permission]
    current: bool


class WorkspaceCreate(StrictModel):
    name: WorkspaceName


class WorkspaceMemberWrite(StrictModel):
    email: EmailAddress
    role: Literal["member", "viewer"] = "member"
    confined: bool | None = Field(
        default=None,
        description=(
            "True keeps this person out of every workspace they are not a member of, the "
            "default one included. Leave it out to keep their current setting."
        ),
    )


class WorkspaceMemberRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    email: str
    name: str | None
    role: Literal["member", "viewer"]
    confined: bool
    added_by: str | None
    added_at: datetime


class ServiceAccountCreate(StrictModel):
    name: WorkspaceName
    permissions: list[Permission] = Field(
        default_factory=list,
        max_length=len(Permission),
        description="What it may do in this workspace. Nothing listed means read only.",
    )
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class ServiceAccountRead(ORMModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    permissions: list[Permission]
    token_prefix: str
    created_by: str | None
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None


class ServiceAccountIssued(ServiceAccountRead):
    token: str = Field(
        description="Shown once. Send it as `Authorization: Bearer <token>`; only its hash is kept."
    )
