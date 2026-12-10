from __future__ import annotations

import asyncio
import contextlib
import hashlib
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import object_store
from app.core.config import settings
from app.core.logging import get_logger
from app.database.base import utcnow
from app.database.session import session_scope
from app.models.entities import Artifact, Dataset, DatasetVersion, ExportJob
from app.models.enums import ArtifactKind, ExportStatus
from app.services.lineage_service import content_digest, settled

logger = get_logger(__name__)

PREFIX = "artifacts"
PUSH_BATCH = 50


def object_key(digest: str, suffix: str) -> str:
    return f"{PREFIX}/{digest[:2]}/{digest}{suffix}"


def identifier(digest: str) -> str:
    return f"sha256:{digest}"


@dataclass(slots=True, frozen=True)
class Holding:
    digest: str
    kind: ArtifactKind
    path: Path


async def record(
    session: AsyncSession, path: Path, kind: ArtifactKind, digest: str | None = None
) -> Artifact:
    known = digest if digest else await asyncio.to_thread(content_digest, path)
    suffix = path.suffix.lower()[:16]

    async def find() -> Artifact | None:
        return await session.scalar(select(Artifact).where(Artifact.digest == known))

    async def make() -> Artifact:
        size = (await asyncio.to_thread(path.stat)).st_size if path.exists() else 0
        return Artifact(
            digest=known,
            kind=kind,
            suffix=suffix,
            size_bytes=size,
            object_key=object_key(known, suffix),
        )

    artifact = await settled(session, find, make)
    artifact.released_at = None
    return artifact


async def holdings(session: AsyncSession) -> list[Holding]:
    versions = await session.execute(
        select(DatasetVersion.content_sha256, DatasetVersion.parquet_path).join(
            Dataset, Dataset.id == DatasetVersion.dataset_id
        )
    )
    current = await session.execute(
        select(Dataset.content_sha256, Dataset.parquet_path).where(
            Dataset.content_sha256.is_not(None), Dataset.parquet_path.is_not(None)
        )
    )
    exports = await session.execute(
        select(ExportJob.content_sha256, ExportJob.file_path).where(
            ExportJob.status == ExportStatus.READY,
            ExportJob.content_sha256.is_not(None),
            ExportJob.file_path.is_not(None),
        )
    )
    found = {
        (digest, path): kind
        for kind, rows in (
            (ArtifactKind.DATASET_VERSION, versions.all()),
            (ArtifactKind.DATASET_VERSION, current.all()),
            (ArtifactKind.EXPORT, exports.all()),
        )
        for digest, path in rows
        if digest and path
    }
    return [Holding(digest, kind, Path(path)) for (digest, path), kind in found.items()]


def _matches(path: Path, digest: str) -> bool:
    return path.is_file() and content_digest(path) == digest


def _source(candidates: list[Path], digest: str) -> Path | None:
    return next((path for path in candidates if _matches(path, digest)), None)


def _write_atomically(path: Path, body: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(body)
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


async def restore(path: Path, digest: str) -> bool:
    if await asyncio.to_thread(path.exists):
        return await asyncio.to_thread(_matches, path, digest)
    if not object_store.configured():
        return False

    try:
        body = await asyncio.to_thread(
            object_store.get_bytes, object_key(digest, path.suffix.lower()[:16])
        )
    except Exception:
        logger.warning("Could not fetch %s from the bucket", identifier(digest), exc_info=True)
        return False
    if body is None or hashlib.sha256(body).hexdigest() != digest:
        return False

    await asyncio.to_thread(_write_atomically, path, body)
    logger.info("Restored %s to %s from the bucket", identifier(digest), path)
    return True


@dataclass(slots=True)
class Pushed:
    stored: int = 0
    missing: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


async def push_pending(session: AsyncSession, limit: int = PUSH_BATCH) -> Pushed:
    pushed = Pushed()
    if not object_store.configured():
        return pushed

    paths: dict[str, list[Path]] = {}
    for holding in await holdings(session):
        paths.setdefault(holding.digest, []).append(holding.path)
    pending = await session.scalars(
        select(Artifact)
        .where(Artifact.stored_at.is_(None), Artifact.released_at.is_(None))
        .order_by(Artifact.created_at)
        .limit(limit)
    )
    for artifact in pending.all():
        path = await asyncio.to_thread(_source, paths.get(artifact.digest, []), artifact.digest)
        if path is None:
            pushed.missing.append(identifier(artifact.digest))
            continue
        try:
            body = await asyncio.to_thread(path.read_bytes)
            await asyncio.to_thread(object_store.put_bytes, artifact.object_key, body)
        except Exception:
            logger.warning("Could not copy %s to the bucket", artifact.object_key, exc_info=True)
            pushed.failed.append(identifier(artifact.digest))
            continue
        artifact.stored_at = utcnow()
        pushed.stored += 1
    await session.flush()
    return pushed


@dataclass(slots=True)
class Swept:
    released: int = 0
    reclaimed: int = 0
    deleted: list[str] = field(default_factory=list)


async def sweep(session: AsyncSession, now: datetime | None = None) -> Swept:
    moment = now or utcnow()
    referenced = {holding.digest for holding in await holdings(session)}
    swept = Swept()

    for artifact in (await session.scalars(select(Artifact))).all():
        if artifact.digest in referenced:
            if artifact.released_at is not None:
                artifact.released_at = None
                swept.reclaimed += 1
        elif artifact.released_at is None:
            artifact.released_at = moment
            swept.released += 1

    expired = (
        await session.scalars(
            select(Artifact).where(
                Artifact.released_at.is_not(None),
                Artifact.released_at
                < moment - timedelta(days=settings.artifact_release_grace_days),
            )
        )
    ).all()
    for artifact in expired:
        if artifact.stored_at is not None:
            try:
                await asyncio.to_thread(object_store.remove, artifact.object_key)
            except Exception:
                logger.warning("Could not delete %s", artifact.object_key, exc_info=True)
                continue
        swept.deleted.append(identifier(artifact.digest))
        await session.execute(delete(Artifact).where(Artifact.id == artifact.id))

    await session.flush()
    return swept


@dataclass(slots=True)
class RecoveryReport:
    bucket_configured: bool
    referenced: int = 0
    in_bucket: int = 0
    pending: list[str] = field(default_factory=list)
    untracked: list[str] = field(default_factory=list)
    missing_locally: list[str] = field(default_factory=list)
    unrecoverable: list[str] = field(default_factory=list)
    released: int = 0

    @property
    def recoverable(self) -> bool:
        return self.bucket_configured and not (self.pending or self.untracked)

    def as_dict(self) -> dict[str, object]:
        return {
            "bucket_configured": self.bucket_configured,
            "recoverable": self.recoverable,
            "referenced": self.referenced,
            "in_bucket": self.in_bucket,
            "pending": list(self.pending),
            "untracked": list(self.untracked),
            "missing_locally": list(self.missing_locally),
            "unrecoverable": list(self.unrecoverable),
            "released": self.released,
        }


async def check(session: AsyncSession) -> RecoveryReport:
    report = RecoveryReport(bucket_configured=object_store.configured())
    ledger = {
        artifact.digest: artifact for artifact in (await session.scalars(select(Artifact))).all()
    }
    found = await holdings(session)
    report.referenced = len({holding.digest for holding in found})
    report.released = sum(artifact.released_at is not None for artifact in ledger.values())

    for digest in sorted({holding.digest for holding in found}):
        artifact = ledger.get(digest)
        if artifact is None:
            report.untracked.append(identifier(digest))
        elif artifact.stored_at is None:
            report.pending.append(identifier(digest))
        else:
            report.in_bucket += 1

    for holding in found:
        if not await asyncio.to_thread(holding.path.is_file):
            report.missing_locally.append(f"{identifier(holding.digest)} at {holding.path}")
            stored = ledger.get(holding.digest)
            if stored is None or stored.stored_at is None:
                report.unrecoverable.append(identifier(holding.digest))
    return report


@dataclass(slots=True)
class Restored:
    restored: list[str] = field(default_factory=list)
    present: int = 0
    failed: list[str] = field(default_factory=list)


async def restore_all(session: AsyncSession) -> Restored:
    outcome = Restored()
    for holding in await holdings(session):
        if await asyncio.to_thread(_matches, holding.path, holding.digest):
            outcome.present += 1
        elif await restore(holding.path, holding.digest):
            outcome.restored.append(f"{identifier(holding.digest)} to {holding.path}")
        else:
            outcome.failed.append(f"{identifier(holding.digest)} at {holding.path}")
    return outcome


async def track_untracked(session: AsyncSession) -> int:
    ledger = set((await session.scalars(select(Artifact.digest))).all())
    added = 0
    for holding in await holdings(session):
        if holding.digest in ledger or not await asyncio.to_thread(holding.path.is_file):
            continue
        await record(session, holding.path, holding.kind, holding.digest)
        ledger.add(holding.digest)
        added += 1
    return added


async def maintain() -> None:
    async with session_scope() as session:
        await track_untracked(session)
        await push_pending(session)
        await sweep(session)


class Keeper:
    def __init__(self) -> None:
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is not None or not object_store.configured():
            return
        self._task = asyncio.create_task(self._run(), name="artifact-keeper")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    async def _run(self) -> None:
        while True:
            try:
                await maintain()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning(
                    "Copying artifacts to the bucket failed; will try again", exc_info=True
                )
            await asyncio.sleep(settings.artifact_push_seconds)


keeper = Keeper()
