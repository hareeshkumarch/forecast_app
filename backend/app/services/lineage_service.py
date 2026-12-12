from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, TypeVar

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, ForecastError
from app.core.storage import file_exists
from app.models.entities import (
    ActualObservation,
    ActualsFeed,
    Dataset,
    DatasetColumn,
    DatasetVersion,
    ForecastRun,
)
from app.models.enums import ActualsCheck, ArtifactKind

CHUNK_BYTES = 1 << 20
SHORT_DIGEST = 12
SETTLE_ATTEMPTS = 3

Row = TypeVar("Row")


def content_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def config_snapshot(dataset: Dataset, columns: list[DatasetColumn]) -> dict[str, Any]:
    return {
        "time_column": dataset.time_column,
        "target_column": dataset.target_column,
        "frequency": None if dataset.frequency is None else dataset.frequency.value,
        "horizon": dataset.horizon,
        "run_defaults": dataset.run_defaults or None,
        "columns": [
            {"name": column.name, "kind": column.kind.value, "role": column.role.value}
            for column in columns
        ],
    }


def config_digest(snapshot: dict[str, Any]) -> str:
    canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def stamp_content(dataset: Dataset) -> str | None:
    if dataset.content_sha256 is None and await file_exists(dataset.parquet_path):
        dataset.content_sha256 = await asyncio.to_thread(
            content_digest, Path(dataset.parquet_path or "")
        )
    return dataset.content_sha256


async def current_version(session: AsyncSession, dataset: Dataset) -> DatasetVersion | None:
    content = await stamp_content(dataset)
    if content is None:
        return None

    columns = await session.scalars(
        select(DatasetColumn)
        .where(DatasetColumn.dataset_id == dataset.id)
        .order_by(DatasetColumn.position, DatasetColumn.name)
    )
    snapshot = config_snapshot(dataset, list(columns.all()))
    config = config_digest(snapshot)

    async def find() -> DatasetVersion | None:
        return await session.scalar(
            select(DatasetVersion).where(
                DatasetVersion.dataset_id == dataset.id,
                DatasetVersion.content_sha256 == content,
                DatasetVersion.config_sha256 == config,
            )
        )

    async def make() -> DatasetVersion:
        latest = await session.scalar(
            select(func.max(DatasetVersion.number)).where(DatasetVersion.dataset_id == dataset.id)
        )
        return DatasetVersion(
            dataset_id=dataset.id,
            number=(latest or 0) + 1,
            content_sha256=content,
            config_sha256=config,
            config=snapshot,
            parquet_path=dataset.parquet_path or "",
            row_count=dataset.row_count,
            date_range_start=dataset.date_range_start,
            date_range_end=dataset.date_range_end,
        )

    version = await settled(session, find, make)

    from app.services import artifact_service

    await artifact_service.record(
        session, Path(version.parquet_path), ArtifactKind.DATASET_VERSION, version.content_sha256
    )
    return version


async def versions_of(session: AsyncSession, dataset_id: uuid.UUID) -> list[DatasetVersion]:
    result = await session.scalars(
        select(DatasetVersion)
        .where(DatasetVersion.dataset_id == dataset_id)
        .order_by(DatasetVersion.number.desc())
    )
    return list(result.all())


@dataclass(slots=True, frozen=True)
class PinnedInput:
    number: int
    content_sha256: str
    parquet_path: str


async def pinned_input(session: AsyncSession, run: ForecastRun) -> PinnedInput | None:
    if run.dataset_version_id is None:
        return None
    version = await session.get(DatasetVersion, run.dataset_version_id)
    if version is None or version.dataset_id != run.dataset_id:
        raise ForecastError(
            "The pinned version is unavailable for this dataset. Restore it or start a new run."
        )
    return PinnedInput(version.number, version.content_sha256, version.parquet_path)


def input_path(dataset: Dataset, pinned: PinnedInput | None) -> Path:
    return Path(pinned.parquet_path if pinned is not None else dataset.parquet_path or "")


async def verify_input(path: Path, pinned: PinnedInput | None) -> None:
    if pinned is None:
        return
    if not await file_exists(path):
        from app.services import artifact_service

        await artifact_service.restore(path, pinned.content_sha256)
    if not await file_exists(path):
        raise ForecastError(
            f"The stored file for version {pinned.number} this run was pinned to is gone. "
            "Re-upload the dataset and start a new run."
        )
    found = await asyncio.to_thread(content_digest, path)
    if found != pinned.content_sha256:
        raise ForecastError(
            f"The stored data no longer matches version {pinned.number} this run was pinned to "
            f"(expected {pinned.content_sha256[:SHORT_DIGEST]}, found {found[:SHORT_DIGEST]}). "
            "Re-upload the dataset and start a new run."
        )


def feed_name(run: ForecastRun) -> str:
    return f"{run.target_column} actuals ({run.frequency.value}, {run.aggregation.value})"[:300]


async def feed_for(session: AsyncSession, run: ForecastRun) -> ActualsFeed:
    async def find() -> ActualsFeed | None:
        return await session.scalar(
            select(ActualsFeed).where(
                ActualsFeed.dataset_id == run.dataset_id,
                ActualsFeed.time_column == run.time_column,
                ActualsFeed.target_column == run.target_column,
                ActualsFeed.frequency == run.frequency,
                ActualsFeed.aggregation == run.aggregation,
            )
        )

    async def make() -> ActualsFeed:
        return ActualsFeed(
            dataset_id=run.dataset_id,
            name=feed_name(run),
            time_column=run.time_column,
            target_column=run.target_column,
            frequency=run.frequency,
            aggregation=run.aggregation,
        )

    return await settled(session, find, make)


async def settled(
    session: AsyncSession,
    find: Callable[[], Awaitable[Row | None]],
    make: Callable[[], Awaitable[Row]],
) -> Row:
    await session.flush()
    for _ in range(SETTLE_ATTEMPTS):
        existing = await find()
        if existing is not None:
            return existing
        try:
            async with session.begin_nested():
                made = await make()
                session.add(made)
            return made
        except IntegrityError:
            continue
    raise ConflictError("Another change to this dataset landed at the same moment. Try again.")


@dataclass(slots=True, frozen=True)
class FeedCoverage:
    feed: ActualsFeed
    first_period: date | None
    last_period: date | None
    periods: int
    series: int
    readings: int
    revised: int
    last_revised_at: datetime | None
    sources: int


async def coverage(session: AsyncSession, feed: ActualsFeed) -> FeedCoverage:
    in_feed = ActualObservation.feed_id == feed.id
    first, last, periods, series, readings, revised_at, sources = (
        await session.execute(
            select(
                func.min(ActualObservation.target_date),
                func.max(ActualObservation.target_date),
                func.count(func.distinct(ActualObservation.target_date)),
                func.count(func.distinct(ActualObservation.series_key)),
                func.count(),
                func.max(ActualObservation.revised_at),
                func.count(func.distinct(ActualObservation.source_dataset_id)),
            ).where(in_feed)
        )
    ).one()

    restated = (
        select(ActualObservation.series_key, ActualObservation.target_date)
        .where(in_feed)
        .group_by(ActualObservation.series_key, ActualObservation.target_date)
        .having(func.count() > 1)
        .subquery()
    )
    revised = await session.scalar(select(func.count()).select_from(restated))

    return FeedCoverage(
        feed=feed,
        first_period=first,
        last_period=last,
        periods=int(periods or 0),
        series=int(series or 0),
        readings=int(readings or 0),
        revised=int(revised or 0),
        last_revised_at=revised_at,
        sources=int(sources or 0),
    )


async def feeds_of(session: AsyncSession, dataset_id: uuid.UUID) -> list[FeedCoverage]:
    result = await session.scalars(
        select(ActualsFeed).where(ActualsFeed.dataset_id == dataset_id).order_by(ActualsFeed.name)
    )
    return [await coverage(session, feed) for feed in result.all()]


@dataclass(slots=True, frozen=True)
class VersionRef:
    version: DatasetVersion
    dataset_name: str

    @property
    def reference(self) -> str:
        return (
            f"{self.dataset_name} v{self.version.number} · "
            f"{self.version.content_sha256[:SHORT_DIGEST]}"
        )


@dataclass(slots=True, frozen=True)
class Lineage:
    trained_on: VersionRef | None
    actuals: FeedCoverage | None
    scored_against: VersionRef | None
    check: ActualsCheck | None


async def lineage_of(session: AsyncSession, run: ForecastRun) -> Lineage:
    feed = (
        None if run.actuals_feed_id is None else await session.get(ActualsFeed, run.actuals_feed_id)
    )
    return Lineage(
        trained_on=await _version_ref(session, run.dataset_version_id),
        actuals=None if feed is None else await coverage(session, feed),
        scored_against=await _version_ref(session, run.scored_version_id),
        check=run.actuals_check,
    )


async def _version_ref(session: AsyncSession, version_id: uuid.UUID | None) -> VersionRef | None:
    if version_id is None:
        return None
    return (await version_refs(session, [version_id])).get(version_id)


async def version_refs(
    session: AsyncSession, version_ids: list[uuid.UUID]
) -> dict[uuid.UUID, VersionRef]:
    if not version_ids:
        return {}
    result = await session.execute(
        select(DatasetVersion, Dataset.name)
        .join(Dataset, Dataset.id == DatasetVersion.dataset_id)
        .where(DatasetVersion.id.in_(set(version_ids)))
    )
    return {
        version.id: VersionRef(version=version, dataset_name=name) for version, name in result.all()
    }
