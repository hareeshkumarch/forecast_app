from __future__ import annotations

import uuid

from sqlalchemy import func, inspect, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import broadcast, email_templates, mailer
from app.core.auth import AuthenticatedUser, ForbiddenError
from app.core.config import settings
from app.core.errors import AppError
from app.core.logging import get_logger
from app.database.base import utcnow
from app.models.entities import AccessAudit, AppUser
from app.models.enums import AccessRole, AccessStatus

logger = get_logger(__name__)


def is_configured_admin(email: str) -> bool:
    return bool(email) and email.lower() in settings.auth_admin_emails


def is_admin(email: str, role: AccessRole | None = None) -> bool:
    return role is AccessRole.ADMIN or is_configured_admin(email)


_SEEN = "access_rows"


def _seen(session: AsyncSession) -> dict[str, AppUser] | None:
    info = getattr(session, "info", None)
    return None if info is None else info.setdefault(_SEEN, {})


async def status_of(session: AsyncSession, user: AuthenticatedUser) -> AppUser | None:
    if user.is_anonymous or not user.id:
        return None

    # One request asks this up to three times before its route runs: the approval gate, the
    # workspace lookup and the permission guard. The row is kept for the life of the session
    # and read again only if a rollback has expired it.
    seen = _seen(session)
    known = seen.get(user.id) if seen is not None else None
    if known is not None and not inspect(known).expired:
        return known

    row = await session.scalar(select(AppUser).where(AppUser.subject == user.id))
    if seen is not None and row is not None:
        seen[user.id] = row
    return row


async def resolve(session: AsyncSession, user: AuthenticatedUser) -> AppUser | None:
    if user.is_anonymous or not user.id:
        return None

    row = await session.scalar(select(AppUser).where(AppUser.subject == user.id))

    invited = False
    if row is None and user.email:
        waiting = await session.scalar(
            select(AppUser).where(AppUser.email == user.email, AppUser.subject.is_(None))
        )
        if waiting is not None:
            if not user.email_verified:
                raise ForbiddenError(
                    "An invitation is waiting for this address, but this sign-in has not "
                    "confirmed it. Confirm the address with your identity provider and sign "
                    "in again."
                )
            row = waiting
            row.subject = user.id
            invited = True

    created = row is None

    if row is None:
        row = AppUser(
            subject=user.id,
            email=user.email,
            status=_initial_status(user.claimed_email),
            role=AccessRole.ADMIN if is_configured_admin(user.claimed_email) else AccessRole.MEMBER,
        )
        session.add(row)

    row.email = user.email or row.email
    row.name = user.name or row.name
    row.picture_url = user.picture or row.picture_url
    row.last_seen_at = utcnow()

    if is_configured_admin(user.claimed_email):
        row.role = AccessRole.ADMIN
        if row.status is not AccessStatus.APPROVED:
            row.status = AccessStatus.APPROVED
            row.decided_at = utcnow()
            row.decided_by = "administrator list"
            _record(session, APPROVED, row, detail="named in AUTH_ADMIN_EMAILS")

    await session.flush()

    if created and row.status is AccessStatus.PENDING:
        _record(session, REQUESTED, row)
        await mark_requested(session, row)
        _announce(row)
    elif invited:
        logger.info("%s claimed the invitation waiting for that address.", row.email)

    return row


def _app_url() -> str:
    return settings.public_api_base_url.rstrip("/") + "/dashboard"


def _as_mail(message: email_templates.Message) -> dict[str, str]:
    return {"subject": message.subject, "text": message.text, "html": message.html}


def _initial_status(email: str) -> AccessStatus:
    if not settings.auth_require_approval or is_admin(email):
        return AccessStatus.APPROVED
    return AccessStatus.PENDING


async def mark_requested(session: AsyncSession, row: AppUser) -> None:
    row.requested_at = utcnow()
    await session.flush()
    mailer.queue(session, [row.email], **_as_mail(email_templates.request_received(_app_url())))


async def pending(session: AsyncSession) -> list[AppUser]:
    result = await session.execute(
        select(AppUser)
        .where(AppUser.status == AccessStatus.PENDING)
        .order_by(AppUser.created_at.desc())
    )
    return list(result.scalars().all())


async def owner_id(session: AsyncSession, user: AuthenticatedUser) -> uuid.UUID | None:
    row = await resolve(session, user)
    return row.id if row is not None else None


async def everyone(session: AsyncSession) -> list[AppUser]:
    result = await session.execute(
        select(AppUser).order_by(
            (AppUser.status != AccessStatus.PENDING),
            AppUser.created_at.desc(),
        )
    )
    return list(result.scalars().all())


class LastAdminError(AppError):
    status_code = 409
    code = "last_administrator"


async def set_status(
    session: AsyncSession, target: AppUser, status: AccessStatus, *, decided_by: str
) -> AppUser:
    if status is not AccessStatus.APPROVED and is_configured_admin(target.email):
        raise LastAdminError(
            f"{target.email} is named in this deployment's administrator list and cannot be "
            "refused from here. Remove them from AUTH_ADMIN_EMAILS first."
        )

    was = target.status
    target.status = status
    target.decided_at = utcnow()
    target.decided_by = decided_by
    await session.flush()

    if status is not was:
        if status is AccessStatus.APPROVED:
            action = RESTORED if was is AccessStatus.REJECTED else APPROVED
        else:
            action = REVOKED if was is AccessStatus.APPROVED else REJECTED
        _record(session, action, target, actor=decided_by, detail=f"from {was.value}")
        await _tell_decision(session, target, status)
        _announce(target)
    return target


REQUESTED = "requested"
APPROVED = "approved"
REJECTED = "rejected"
REVOKED = "revoked"
RESTORED = "restored"
PROMOTED = "promoted"
DEMOTED = "demoted"
INVITED = "invited"
REMOVED = "removed"


def _record(
    session: AsyncSession,
    action: str,
    row: AppUser,
    *,
    actor: str | None = None,
    detail: str | None = None,
) -> None:
    session.add(
        AccessAudit(
            action=action,
            subject_email=row.email,
            subject_id=row.id,
            actor_email=actor,
            detail=detail,
        )
    )


async def history(session: AsyncSession, limit: int = 200) -> list[AccessAudit]:
    result = await session.execute(select(AccessAudit).order_by(AccessAudit.at.desc()).limit(limit))
    return list(result.scalars().all())


def _announce(row: AppUser) -> None:
    _announce_id(row.id)


def _announce_id(user_id: object) -> None:
    broadcast.publish(broadcast.topic_for_user(user_id), broadcast.ACCESS)
    broadcast.publish(broadcast.PEOPLE, broadcast.PEOPLE)


async def _tell_decision(session: AsyncSession, row: AppUser, status: AccessStatus) -> None:
    if status is not AccessStatus.APPROVED:
        return
    mailer.queue(session, [row.email], **_as_mail(email_templates.access_approved(_app_url())))


async def invite(session: AsyncSession, email: str, *, invited_by: str) -> AppUser:
    address = email.strip().lower()
    existing = await session.scalar(select(AppUser).where(AppUser.email == address))

    if existing is not None:
        existing.status = AccessStatus.APPROVED
        existing.decided_at = utcnow()
        existing.decided_by = invited_by
        existing.invited_at = utcnow()
        existing.invited_by = invited_by
        await session.flush()
        _record(session, INVITED, existing, actor=invited_by, detail="re-invited")
        mailer.queue(session, [address], **_as_mail(email_templates.access_approved(_app_url())))
        _announce(existing)
        return existing

    row = AppUser(
        subject=None,
        email=address,
        status=AccessStatus.APPROVED,
        role=AccessRole.MEMBER,
        decided_at=utcnow(),
        decided_by=invited_by,
        invited_at=utcnow(),
        invited_by=invited_by,
    )
    session.add(row)
    await session.flush()

    _record(session, INVITED, row, actor=invited_by)
    mailer.queue(session, [address], **_as_mail(email_templates.access_approved(_app_url())))
    _announce(row)
    return row


async def set_role(
    session: AsyncSession, target: AppUser, role: AccessRole, *, decided_by: str
) -> AppUser:
    if role is not AccessRole.ADMIN and is_configured_admin(target.email):
        raise LastAdminError(
            f"{target.email} is named in this deployment's administrator list, so removing the "
            "role here would not take effect. Remove them from AUTH_ADMIN_EMAILS instead."
        )

    if role is not AccessRole.ADMIN and await _admin_count(session) <= 1:
        raise LastAdminError(
            "This is the only administrator left. Promote somebody else before stepping down, "
            "or nobody will be able to approve anyone again."
        )

    was = target.role
    target.role = role
    if role is AccessRole.ADMIN and target.status is not AccessStatus.APPROVED:
        target.status = AccessStatus.APPROVED
        target.decided_at = utcnow()
    target.decided_by = decided_by
    await session.flush()

    if role is not was:
        _record(
            session,
            PROMOTED if role is AccessRole.ADMIN else DEMOTED,
            target,
            actor=decided_by,
            detail=f"{was.value} -> {role.value}",
        )
        _announce(target)
    return target


async def remove(session: AsyncSession, target: AppUser, *, removed_by: str | None = None) -> None:
    if is_configured_admin(target.email):
        raise LastAdminError(
            f"{target.email} is named in this deployment's administrator list. Remove them from "
            "AUTH_ADMIN_EMAILS first, or they will simply return on their next sign-in."
        )

    if target.role is AccessRole.ADMIN and await _admin_count(session) <= 1:
        raise LastAdminError(
            "This is the only administrator left. Promote somebody else first, or nobody will "
            "be able to approve anyone again."
        )

    identifier = target.id

    _record(session, REMOVED, target, actor=removed_by, detail=f"was {target.status.value}")

    await session.delete(target)
    await session.flush()

    _announce_id(identifier)


async def _admin_count(session: AsyncSession) -> int:
    return int(
        await session.scalar(
            select(func.count())
            .select_from(AppUser)
            .where(AppUser.role == AccessRole.ADMIN, AppUser.status == AccessStatus.APPROVED)
        )
        or 0
    )
