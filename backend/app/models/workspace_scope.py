from __future__ import annotations

from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria
from sqlalchemy.orm.attributes import get_history

from app.core.workspace import DEFAULT_WORKSPACE_ID, OutsideWorkspace, active
from app.models.entities import WorkspaceScoped


def confine(state: ORMExecuteState) -> None:
    current = active()
    if (
        current is None
        or state.is_column_load
        or state.is_relationship_load
        or not (state.is_select or state.is_update or state.is_delete)
    ):
        return
    state.statement = state.statement.options(
        with_loader_criteria(
            WorkspaceScoped,
            lambda cls: cls.workspace_id == current,
            include_aliases=True,
        )
    )


def assign(session: Session, _flush_context: Any, _instances: Any) -> None:
    current = active()
    for instance in session.new:
        if not isinstance(instance, WorkspaceScoped):
            continue
        if instance.workspace_id is None:
            instance.workspace_id = current or DEFAULT_WORKSPACE_ID
        elif current is not None and instance.workspace_id != current:
            raise OutsideWorkspace(
                f"This {type(instance).__name__} belongs to another workspace and cannot be "
                "written from this one."
            )

    if current is None:
        return
    for instance in session.dirty:
        if not isinstance(instance, WorkspaceScoped):
            continue
        if get_history(instance, "workspace_id").has_changes():
            raise OutsideWorkspace(
                f"A {type(instance).__name__} cannot be moved to another workspace."
            )


def install(target: Any = Session) -> None:
    if not event.contains(target, "do_orm_execute", confine):
        event.listen(target, "do_orm_execute", confine)
    if not event.contains(target, "before_flush", assign):
        event.listen(target, "before_flush", assign)
