from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, TypeVar

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.auth import AuthenticatedUser
from app.core.config import settings
from app.core.logging import get_logger, request_id
from app.core.workspace import DEFAULT_WORKSPACE_ID, active
from app.database.session import session_scope
from app.models.entities import DataAudit, ForecastRun
from app.models.enums import RunStatus

logger = get_logger(__name__)

Endpoint = TypeVar("Endpoint", bound=Callable[..., Any])

READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
SECRET_HINTS = ("password", "secret", "token", "credential", "key", "auth", "cookie")
NOTE_KEY = "audit_note"
MAX_TEXT = 300


class Outcome(StrEnum):
    SUCCEEDED = "succeeded"
    REFUSED = "refused"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class AuditSpec:
    resource_type: str
    action: str
    key: str | None = None


AUDITED: dict[Callable[..., Any], AuditSpec] = {}


def audited(
    resource_type: str, action: str, *, key: str | None = None
) -> Callable[[Endpoint], Endpoint]:
    def mark(endpoint: Endpoint) -> Endpoint:
        AUDITED[endpoint] = AuditSpec(resource_type, action, key)
        return endpoint

    return mark


def resource_types() -> list[str]:
    return sorted({spec.resource_type for spec in AUDITED.values()} | {"forecast_run"})


def note(
    request: Request,
    *,
    resource_id: object | None = None,
    name: str | None = None,
    **detail: object,
) -> None:
    held = getattr(request.state, NOTE_KEY, None) or {"detail": {}}
    if resource_id is not None:
        held["resource_id"] = str(resource_id)
    if name is not None:
        held["name"] = name
    held["detail"].update(detail)
    setattr(request.state, NOTE_KEY, held)


def outcome_for(status_code: int) -> Outcome:
    if status_code < 400:
        return Outcome.SUCCEEDED
    return Outcome.REFUSED if status_code < 500 else Outcome.FAILED


def scrubbed(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): scrubbed(item)
            for key, item in value.items()
            if not any(hint in str(key).lower() for hint in SECRET_HINTS)
        }
    if isinstance(value, list | tuple):
        return [scrubbed(item) for item in value]
    if isinstance(value, str):
        return value[:MAX_TEXT]
    if value is None or isinstance(value, bool | int | float):
        return value
    return str(value)[:MAX_TEXT]


async def record(
    *,
    resource_type: str,
    action: str,
    outcome: Outcome,
    actor_email: str | None = None,
    resource_id: str | None = None,
    resource_name: str | None = None,
    status_code: int | None = None,
    detail: dict[str, Any] | None = None,
    workspace_id: uuid.UUID | None = None,
) -> None:
    traced = request_id.get()
    entry = DataAudit(
        workspace_id=workspace_id or active() or DEFAULT_WORKSPACE_ID,
        workspace=settings.workspace_name,
        actor_email=actor_email or None,
        resource_type=resource_type,
        resource_id=resource_id,
        resource_name=None if resource_name is None else resource_name[:MAX_TEXT],
        action=action,
        outcome=outcome.value,
        status_code=status_code,
        request_id=None if traced == "-" else traced,
        detail=scrubbed(detail) if detail else None,
    )
    try:
        async with session_scope() as session:
            session.add(entry)
    except Exception:
        logger.exception("Could not record the audit entry for %s %s", resource_type, action)


async def record_request(scope: Scope, status_code: int) -> None:
    spec = AUDITED.get(scope.get("endpoint"))  # type: ignore[arg-type]
    if spec is None:
        return

    state = scope.get("state") or {}
    held = state.get(NOTE_KEY) or {}
    user = state.get("user")
    path_params = scope.get("path_params") or {}
    resource_id = held.get("resource_id") or (
        str(path_params[spec.key]) if spec.key and spec.key in path_params else None
    )

    await record(
        resource_type=spec.resource_type,
        action=spec.action,
        outcome=outcome_for(status_code),
        actor_email=user.id
        if isinstance(user, AuthenticatedUser) and user.is_service
        else getattr(user, "email", None),
        resource_id=resource_id,
        resource_name=held.get("name"),
        status_code=status_code,
        detail=held.get("detail") or None,
        workspace_id=state.get("workspace_id"),
    )


async def record_run_finish(run_id: uuid.UUID) -> None:
    async with session_scope() as session:
        run = await session.get(ForecastRun, run_id)
        if run is None or run.status not in (RunStatus.COMPLETED, RunStatus.FAILED):
            return
        name, error, finished = run.name, run.error_message, run.status is RunStatus.COMPLETED
        workspace_id = run.workspace_id

    await record(
        resource_type="forecast_run",
        action="finish",
        outcome=Outcome.SUCCEEDED if finished else Outcome.FAILED,
        resource_id=str(run_id),
        resource_name=name,
        detail=None if finished or not error else {"error": error},
        workspace_id=workspace_id,
    )


class DataAuditMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] in READ_METHODS:
            await self.app(scope, receive, send)
            return

        status_code = 500

        async def capture(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, capture)
        finally:
            await record_request(scope, status_code)


async def history(
    session: AsyncSession,
    *,
    resource_type: str | None = None,
    resource_id: str | None = None,
    action: str | None = None,
    outcome: Outcome | None = None,
    actor: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[int, list[DataAudit]]:
    query = select(DataAudit).where(DataAudit.workspace == settings.workspace_name)
    if resource_type:
        query = query.where(DataAudit.resource_type == resource_type)
    if resource_id:
        query = query.where(DataAudit.resource_id == resource_id)
    if action:
        query = query.where(DataAudit.action == action)
    if outcome is not None:
        query = query.where(DataAudit.outcome == outcome.value)
    if actor:
        query = query.where(
            func.lower(DataAudit.actor_email).contains(actor.strip().lower(), autoescape=True)
        )
    if since is not None:
        query = query.where(DataAudit.at >= since)
    if until is not None:
        query = query.where(DataAudit.at <= until)

    total = await session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = await session.scalars(
        query.order_by(DataAudit.at.desc(), DataAudit.id.desc()).limit(limit).offset(offset)
    )
    return int(total), list(rows)
