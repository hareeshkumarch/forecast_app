from __future__ import annotations

import uuid
from typing import Literal, cast

from fastapi import APIRouter, Depends, Request, Response, status

from app.api.deps import CurrentUser, SessionDep, require
from app.core.permissions import Permission
from app.models.entities import AppUser, WorkspaceMember
from app.models.enums import AccessRole
from app.schemas.workspace import (
    ServiceAccountCreate,
    ServiceAccountIssued,
    ServiceAccountRead,
    WorkspaceCreate,
    WorkspaceMemberRead,
    WorkspaceMemberWrite,
    WorkspaceRead,
)
from app.services import audit_service, workspace_service

router = APIRouter(prefix="/workspaces", tags=["workspaces"])

administer = [Depends(require(Permission.USER_MANAGE))]


def _member(member: WorkspaceMember, person: AppUser) -> WorkspaceMemberRead:
    return WorkspaceMemberRead(
        user_id=person.id,
        email=person.email,
        name=person.name,
        role=cast(Literal["member", "viewer"], member.role.value),
        confined=person.confined,
        added_by=member.added_by,
        added_at=member.created_at,
    )


@router.get(
    "",
    response_model=list[WorkspaceRead],
    summary="The workspaces this caller may use",
    description=(
        "Choose one per request with the `X-Workspace-Id` header; without it a request acts "
        "in the default workspace, or in the caller's only one."
    ),
)
async def list_workspaces(
    session: SessionDep, user: CurrentUser, request: Request
) -> list[WorkspaceRead]:
    current = request.state.workspace_id
    return [
        WorkspaceRead(
            id=workspace.id,
            name=workspace.name,
            created_at=workspace.created_at,
            permissions=sorted(grants),
            current=workspace.id == current,
        )
        for workspace, grants in await workspace_service.available(session, user)
    ]


@router.post(
    "",
    response_model=WorkspaceRead,
    status_code=status.HTTP_201_CREATED,
    summary="Open a workspace",
)
@audit_service.audited("workspace", "create")
async def create_workspace(
    payload: WorkspaceCreate, session: SessionDep, request: Request
) -> WorkspaceRead:
    workspace = await workspace_service.create(session, payload.name)
    await session.commit()
    audit_service.note(request, resource_id=workspace.id, name=workspace.name)
    return WorkspaceRead(
        id=workspace.id,
        name=workspace.name,
        created_at=workspace.created_at,
        permissions=sorted(Permission),
        current=False,
    )


@router.get(
    "/{workspace_id}/members",
    response_model=list[WorkspaceMemberRead],
    summary="Who has been added to a workspace",
    dependencies=administer,
)
async def list_members(workspace_id: uuid.UUID, session: SessionDep) -> list[WorkspaceMemberRead]:
    return [
        _member(member, person)
        for member, person in await workspace_service.members(session, workspace_id)
    ]


@router.put(
    "/{workspace_id}/members",
    response_model=WorkspaceMemberRead,
    summary="Add someone to a workspace, or change their role in it",
    dependencies=administer,
)
@audit_service.audited("workspace", "add_member", key="workspace_id")
async def put_member(
    workspace_id: uuid.UUID,
    payload: WorkspaceMemberWrite,
    session: SessionDep,
    user: CurrentUser,
    request: Request,
) -> WorkspaceMemberRead:
    member, person = await workspace_service.add_member(
        session,
        workspace_id,
        email=payload.email,
        role=AccessRole(payload.role),
        confined=payload.confined,
        added_by=user.email or None,
    )
    await session.commit()
    audit_service.note(request, member=person.email, role=payload.role, confined=person.confined)
    return _member(member, person)


@router.delete(
    "/{workspace_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Take someone out of a workspace",
    dependencies=administer,
)
@audit_service.audited("workspace", "remove_member", key="workspace_id")
async def delete_member(
    workspace_id: uuid.UUID, user_id: uuid.UUID, session: SessionDep, request: Request
) -> Response:
    await workspace_service.remove_member(session, workspace_id, user_id)
    await session.commit()
    audit_service.note(request, member=str(user_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{workspace_id}/service-accounts",
    response_model=list[ServiceAccountRead],
    summary="Credentials for automated jobs in a workspace",
    dependencies=administer,
)
async def list_service_accounts(
    workspace_id: uuid.UUID, session: SessionDep
) -> list[ServiceAccountRead]:
    return [
        ServiceAccountRead.model_validate(account)
        for account in await workspace_service.accounts(session, workspace_id)
    ]


@router.post(
    "/{workspace_id}/service-accounts",
    response_model=ServiceAccountIssued,
    status_code=status.HTTP_201_CREATED,
    summary="Issue a credential that can act only in this workspace",
    description=(
        "The token is in this response and nowhere else. It acts only in this workspace, "
        "with only the permissions listed, and never manages people or reads the audit log."
    ),
    dependencies=administer,
)
@audit_service.audited("service_account", "issue", key="workspace_id")
async def issue_service_account(
    workspace_id: uuid.UUID,
    payload: ServiceAccountCreate,
    session: SessionDep,
    user: CurrentUser,
    request: Request,
) -> ServiceAccountIssued:
    issued = await workspace_service.issue(
        session,
        workspace_id,
        name=payload.name,
        permissions=payload.permissions,
        expires_in_days=payload.expires_in_days,
        created_by=user.email or None,
    )
    await session.commit()
    account = issued.account
    audit_service.note(
        request,
        resource_id=account.id,
        name=account.name,
        permissions=account.permissions,
        expires_at=account.expires_at,
    )
    return ServiceAccountIssued(
        **ServiceAccountRead.model_validate(account).model_dump(), token=issued.token
    )


@router.delete(
    "/{workspace_id}/service-accounts/{account_id}",
    response_model=ServiceAccountRead,
    summary="Revoke a service credential",
    dependencies=administer,
)
@audit_service.audited("service_account", "revoke", key="account_id")
async def revoke_service_account(
    workspace_id: uuid.UUID, account_id: uuid.UUID, session: SessionDep, request: Request
) -> ServiceAccountRead:
    account = await workspace_service.revoke(session, workspace_id, account_id)
    await session.commit()
    audit_service.note(request, name=account.name)
    return ServiceAccountRead.model_validate(account)
