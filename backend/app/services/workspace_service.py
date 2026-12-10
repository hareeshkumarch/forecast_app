from __future__ import annotations

import asyncio
import hashlib
import secrets
import uuid
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TypeVar

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AuthenticatedUser, AuthError, ForbiddenError
from app.core.config import settings
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.logging import get_logger
from app.core.permissions import EVERYTHING, MEMBER_GRANTS, Permission, granted
from app.core.workspace import DEFAULT_WORKSPACE_ID, in_workspace
from app.database.base import utcnow
from app.database.session import session_scope
from app.models.entities import AppUser, ServiceAccount, Workspace, WorkspaceMember
from app.models.enums import AccessRole
from app.services import user_service
from app.services.job_runner import as_utc

logger = get_logger(__name__)

T = TypeVar("T")

SERVICE_TOKEN_PREFIX = "fsa_"
SERVICE_GRANTABLE = MEMBER_GRANTS
SERVICE_DEFAULT = frozenset({Permission.READ})
MEMBER_ROLES = (AccessRole.MEMBER, AccessRole.VIEWER)
LAST_USED_RESOLUTION = timedelta(minutes=1)


@dataclass(frozen=True, slots=True)
class Access:
    workspace_id: uuid.UUID
    grants: frozenset[Permission]


@dataclass(frozen=True, slots=True)
class Reach:
    everywhere: frozenset[Permission] = frozenset()
    within: dict[uuid.UUID, frozenset[Permission]] = field(default_factory=dict)

    def grants(self, workspace_id: uuid.UUID) -> frozenset[Permission]:
        return self.everywhere or self.within.get(workspace_id, frozenset())


def service_grants(values: Iterable[str]) -> frozenset[Permission]:
    known = {permission.value: permission for permission in Permission}
    return frozenset(known[value] for value in values if value in known) & SERVICE_GRANTABLE


async def reach(session: AsyncSession, user: AuthenticatedUser) -> Reach:
    if user.is_service and user.workspace_id is not None:
        return Reach(within={user.workspace_id: service_grants(user.grants)})
    if user.is_anonymous or not settings.auth_enabled:
        return Reach(everywhere=EVERYTHING)

    row = await user_service.status_of(session, user)
    if user_service.is_admin(user.claimed_email, row.role if row else None):
        return Reach(everywhere=EVERYTHING)
    if row is None:
        return Reach()

    within = {} if row.confined else {DEFAULT_WORKSPACE_ID: granted(row.role)}
    memberships = await session.execute(
        select(WorkspaceMember.workspace_id, WorkspaceMember.role).where(
            WorkspaceMember.user_id == row.id
        )
    )
    for workspace_id, role in memberships:
        within[workspace_id] = granted(role) & MEMBER_GRANTS
    return Reach(within=within)


async def _existing(session: AsyncSession, workspace_id: uuid.UUID) -> Workspace:
    workspace = await session.get(Workspace, workspace_id)
    if workspace is None:
        raise NotFoundError(f"No workspace with id {workspace_id}.")
    return workspace


async def resolve(
    session: AsyncSession, user: AuthenticatedUser, requested: uuid.UUID | None
) -> Access:
    found = await reach(session, user)
    if requested is not None:
        if found.everywhere:
            await _existing(session, requested)
        elif requested not in found.within:
            raise ForbiddenError(
                "This account has no access to that workspace.",
                detail={"workspace_id": str(requested)},
            )
        return Access(requested, found.grants(requested))

    if found.everywhere or DEFAULT_WORKSPACE_ID in found.within or not found.within:
        return Access(DEFAULT_WORKSPACE_ID, found.grants(DEFAULT_WORKSPACE_ID))
    chosen = await session.scalar(
        select(Workspace.id)
        .where(Workspace.id.in_(found.within))
        .order_by(Workspace.created_at, Workspace.name)
        .limit(1)
    )
    workspace_id = chosen or DEFAULT_WORKSPACE_ID
    return Access(workspace_id, found.grants(workspace_id))


async def available(
    session: AsyncSession, user: AuthenticatedUser
) -> list[tuple[Workspace, frozenset[Permission]]]:
    found = await reach(session, user)
    query = select(Workspace).order_by(Workspace.created_at, Workspace.name)
    if not found.everywhere:
        query = query.where(Workspace.id.in_(found.within))
    return [(workspace, found.grants(workspace.id)) for workspace in await session.scalars(query)]


async def ids(session: AsyncSession) -> list[uuid.UUID]:
    return list(
        await session.scalars(select(Workspace.id).order_by(Workspace.created_at, Workspace.name))
    )


async def across(work: Callable[[], Awaitable[T]]) -> list[T]:
    async with session_scope() as session:
        found = await ids(session)

    results: list[T] = []
    for workspace_id in found:
        with in_workspace(workspace_id):
            try:
                results.append(await work())
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("A pass over workspace %s failed", workspace_id, exc_info=True)
    return results


async def create(session: AsyncSession, name: str) -> Workspace:
    cleaned = name.strip()
    if not cleaned:
        raise ValidationError("A workspace needs a name.")
    taken = await session.scalar(
        select(Workspace.id).where(func.lower(Workspace.name) == cleaned.lower())
    )
    if taken is not None:
        raise ConflictError(f"A workspace called '{cleaned}' already exists.")
    workspace = Workspace(name=cleaned)
    session.add(workspace)
    await session.flush()
    return workspace


async def members(
    session: AsyncSession, workspace_id: uuid.UUID
) -> list[tuple[WorkspaceMember, AppUser]]:
    await _existing(session, workspace_id)
    rows = await session.execute(
        select(WorkspaceMember, AppUser)
        .join(AppUser, AppUser.id == WorkspaceMember.user_id)
        .where(WorkspaceMember.workspace_id == workspace_id)
        .order_by(AppUser.email)
    )
    return list(rows.tuples())


async def add_member(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    email: str,
    role: AccessRole,
    confined: bool | None,
    added_by: str | None,
) -> tuple[WorkspaceMember, AppUser]:
    await _existing(session, workspace_id)
    if role not in MEMBER_ROLES:
        raise ValidationError(
            "A workspace role is member or viewer. Administrators reach every workspace "
            "already; make someone one under access management instead."
        )
    address = email.strip().lower()
    person = await session.scalar(select(AppUser).where(func.lower(AppUser.email) == address))
    if person is None:
        raise NotFoundError(
            f"Nobody with the address {address} has signed in or been invited yet. Invite them "
            "first, then add them here."
        )

    member = await session.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == person.id
        )
    )
    if member is None:
        member = WorkspaceMember(workspace_id=workspace_id, user_id=person.id)
        session.add(member)
    member.role = role
    member.added_by = added_by
    if confined is not None:
        person.confined = confined
    await session.flush()
    return member, person


async def remove_member(session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    member = await session.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user_id
        )
    )
    if member is None:
        raise NotFoundError("That person is not a member of this workspace.")
    await session.delete(member)
    await session.flush()


@dataclass(frozen=True, slots=True)
class Issued:
    account: ServiceAccount
    token: str


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def issue(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    name: str,
    permissions: Iterable[Permission],
    expires_in_days: int | None,
    created_by: str | None,
) -> Issued:
    await _existing(session, workspace_id)
    cleaned = name.strip()
    if not cleaned:
        raise ValidationError("A service account needs a name.")
    wanted = frozenset(permissions) or SERVICE_DEFAULT
    refused = wanted - SERVICE_GRANTABLE
    if refused:
        raise ValidationError(
            "A service account can only be given permissions over this workspace's data: "
            + ", ".join(sorted(permission.value for permission in refused))
            + " cannot be granted.",
            detail={"refused": sorted(permission.value for permission in refused)},
        )
    taken = await session.scalar(
        select(ServiceAccount.id).where(
            ServiceAccount.workspace_id == workspace_id,
            func.lower(ServiceAccount.name) == cleaned.lower(),
        )
    )
    if taken is not None:
        raise ConflictError(f"This workspace already has a service account called '{cleaned}'.")

    token = SERVICE_TOKEN_PREFIX + secrets.token_urlsafe(32)
    account = ServiceAccount(
        workspace_id=workspace_id,
        name=cleaned,
        permissions=sorted(permission.value for permission in wanted),
        token_prefix=token[:12],
        token_hash=_digest(token),
        created_by=created_by,
        expires_at=utcnow() + timedelta(days=expires_in_days) if expires_in_days else None,
    )
    session.add(account)
    await session.flush()
    return Issued(account, token)


async def accounts(session: AsyncSession, workspace_id: uuid.UUID) -> list[ServiceAccount]:
    await _existing(session, workspace_id)
    return list(
        await session.scalars(
            select(ServiceAccount)
            .where(ServiceAccount.workspace_id == workspace_id)
            .order_by(ServiceAccount.created_at)
        )
    )


async def revoke(
    session: AsyncSession, workspace_id: uuid.UUID, account_id: uuid.UUID
) -> ServiceAccount:
    account = await session.get(ServiceAccount, account_id)
    if account is None or account.workspace_id != workspace_id:
        raise NotFoundError(f"No service account with id {account_id} in this workspace.")
    if account.revoked_at is None:
        account.revoked_at = utcnow()
        await session.flush()
    return account


async def authenticate(token: str) -> AuthenticatedUser:
    now = utcnow()
    async with session_scope() as session:
        account = await session.scalar(
            select(ServiceAccount).where(ServiceAccount.token_hash == _digest(token))
        )
        if (
            account is None
            or account.revoked_at is not None
            or (account.expires_at is not None and as_utc(account.expires_at) <= now)
        ):
            raise AuthError(
                "This service credential is not valid: it was revoked, it expired, or it never "
                "existed. Issue a new one."
            )
        if account.last_used_at is None or now - as_utc(account.last_used_at) > (
            LAST_USED_RESOLUTION
        ):
            account.last_used_at = now
        return AuthenticatedUser(
            id=f"service:{account.id}",
            email="",
            name=account.name,
            service_account_id=account.id,
            workspace_id=account.workspace_id,
            grants=frozenset(account.permissions or ()),
        )
