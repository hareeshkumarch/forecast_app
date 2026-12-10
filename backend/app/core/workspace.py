from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token

from app.core.errors import AppError, ValidationError

DEFAULT_WORKSPACE_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")
DEFAULT_WORKSPACE_NAME = "Default"

HEADER = "X-Workspace-Id"
QUERY_PARAMETER = "workspace_id"

_active: ContextVar[uuid.UUID | None] = ContextVar("active_workspace", default=None)


class OutsideWorkspace(AppError):
    status_code = 403
    code = "outside_workspace"


def active() -> uuid.UUID | None:
    return _active.get()


def enter(workspace_id: uuid.UUID | None) -> Token[uuid.UUID | None]:
    return _active.set(workspace_id)


def leave(token: Token[uuid.UUID | None]) -> None:
    _active.reset(token)


@contextmanager
def in_workspace(workspace_id: uuid.UUID | None) -> Iterator[None]:
    token = enter(workspace_id)
    try:
        yield
    finally:
        leave(token)


def parse(value: str | None) -> uuid.UUID | None:
    if not value or not value.strip():
        return None
    try:
        return uuid.UUID(value.strip())
    except ValueError as exc:
        raise ValidationError(
            f"'{value[:64]}' is not a workspace id.", detail={"workspace_id": value[:64]}
        ) from exc
