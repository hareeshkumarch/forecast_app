from __future__ import annotations

import math
import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, ValidationError
from app.forecasting.drivers import KnownFuture, Vintages
from app.models.entities import DriverValue
from app.models.enums import DriverKind
from app.services.actuals_service import TOTAL_KEY, series_key
from app.services.job_runner import as_utc

CLOCK_SKEW = timedelta(minutes=5)
SHOWN = 5


@dataclass(slots=True, frozen=True)
class Published:
    name: str
    target_date: date
    value: float
    source: str
    published_at: datetime
    series: Mapping[str, str] | None = None


@dataclass(slots=True, frozen=True)
class Recorded:
    added: int
    unchanged: int


@dataclass(slots=True)
class Summary:
    name: str
    kind: DriverKind
    series: int
    first_date: date
    last_date: date
    versions: int
    latest_published_at: datetime
    sources: list[str] = field(default_factory=list)


Key = tuple[str, str, date, datetime]


async def record(
    session: AsyncSession,
    dataset_id: uuid.UUID,
    kind: DriverKind,
    readings: Sequence[Published],
) -> Recorded:
    if not readings:
        return Recorded(added=0, unchanged=0)

    _check_values(kind, readings)
    names = sorted({reading.name for reading in readings})
    await _check_kinds(session, dataset_id, kind, names)

    stored = await session.execute(
        select(
            DriverValue.name,
            DriverValue.series_key,
            DriverValue.target_date,
            DriverValue.published_at,
            DriverValue.value,
        ).where(DriverValue.dataset_id == dataset_id, DriverValue.name.in_(names))
    )
    known: dict[Key, float] = {
        (name, key, target, as_utc(published)): value
        for name, key, target, published, value in stored.all()
    }

    fresh: dict[Key, Published] = {}
    unchanged = 0
    changed: list[str] = []
    for reading in readings:
        key = (
            reading.name,
            series_key(reading.series),
            reading.target_date,
            as_utc(reading.published_at),
        )
        earlier = known.get(key, fresh[key].value if key in fresh else None)
        if earlier is None:
            fresh[key] = reading
        elif earlier == reading.value:
            unchanged += 1
        else:
            changed.append(f"{reading.name} for {reading.target_date.isoformat()}")

    if changed:
        raise ConflictError(
            f"{len(changed)} value(s) would change a version that was already published "
            f"({', '.join(changed[:SHOWN])}). Publish the correction with a later "
            "published_at instead, so forecasts issued before it keep what they knew.",
            detail={"changed": changed[:SHOWN]},
        )

    session.add_all(
        DriverValue(
            dataset_id=dataset_id,
            name=name,
            kind=kind,
            series_key=key,
            target_date=target,
            value=float(reading.value),
            source=reading.source,
            published_at=published,
        )
        for (name, key, target, published), reading in fresh.items()
    )
    await session.flush()
    return Recorded(added=len(fresh), unchanged=unchanged)


def _check_values(kind: DriverKind, readings: Sequence[Published]) -> None:
    horizon = datetime.now(UTC) + CLOCK_SKEW
    ahead = [reading for reading in readings if as_utc(reading.published_at) > horizon]
    if ahead:
        raise ValidationError(
            f"{len(ahead)} value(s) say they were published in the future. A forecast can only "
            "use what was known when it was issued, so a publication time has to have passed."
        )
    if any(not math.isfinite(reading.value) for reading in readings):
        raise ValidationError("Every driver value has to be a finite number.")
    if kind is DriverKind.AVAILABILITY:
        outside = [reading for reading in readings if not 0.0 <= reading.value <= 1.0]
        if outside:
            raise ValidationError(
                f"{len(outside)} availability value(s) fall outside 0 to 1. Availability is "
                "the share of the period the item could be bought: 1 for always in stock, "
                "0 for out of stock throughout."
            )


async def _check_kinds(
    session: AsyncSession, dataset_id: uuid.UUID, kind: DriverKind, names: list[str]
) -> None:
    recorded = await kinds(session, dataset_id)
    clashes = [name for name in names if recorded.get(name, kind) is not kind]
    if clashes:
        raise ValidationError(
            f"{', '.join(repr(name) for name in clashes)} is already recorded as another kind "
            "of driver on this dataset. Give the new values another name.",
            detail={name: recorded[name].value for name in clashes},
        )


async def kinds(session: AsyncSession, dataset_id: uuid.UUID) -> dict[str, DriverKind]:
    rows = await session.execute(
        select(DriverValue.name, DriverValue.kind)
        .where(DriverValue.dataset_id == dataset_id)
        .distinct()
    )
    return dict(rows.tuples().all())


async def summaries(session: AsyncSession, dataset_id: uuid.UUID) -> list[Summary]:
    grouped = await session.execute(
        select(
            DriverValue.name,
            DriverValue.kind,
            func.count(func.distinct(DriverValue.series_key)),
            func.min(DriverValue.target_date),
            func.max(DriverValue.target_date),
            func.count(func.distinct(DriverValue.published_at)),
            func.max(DriverValue.published_at),
        )
        .where(DriverValue.dataset_id == dataset_id)
        .group_by(DriverValue.name, DriverValue.kind)
        .order_by(DriverValue.name)
    )
    found = {
        name: Summary(
            name=name,
            kind=kind,
            series=int(series),
            first_date=first,
            last_date=last,
            versions=int(versions),
            latest_published_at=as_utc(latest),
        )
        for name, kind, series, first, last, versions, latest in grouped.all()
    }
    sources = await session.execute(
        select(DriverValue.name, DriverValue.source)
        .where(DriverValue.dataset_id == dataset_id)
        .distinct()
        .order_by(DriverValue.name, DriverValue.source)
    )
    for name, source in sources.all():
        found[name].sources.append(source)
    return list(found.values())


async def vintages(
    session: AsyncSession,
    dataset_id: uuid.UUID,
    name: str,
    *,
    keys: Iterable[str] | None = None,
    issued_at: datetime | None = None,
) -> dict[str, Vintages]:
    query = select(
        DriverValue.series_key,
        DriverValue.published_at,
        DriverValue.target_date,
        DriverValue.value,
    ).where(DriverValue.dataset_id == dataset_id, DriverValue.name == name)
    if keys is not None:
        query = query.where(DriverValue.series_key.in_(list(keys)))
    if issued_at is not None:
        query = query.where(DriverValue.published_at <= issued_at)

    readings: dict[str, list[tuple[datetime, date, float]]] = defaultdict(list)
    for key, published, target, value in (await session.execute(query)).all():
        readings[key].append((as_utc(published), target, value))
    return {key: Vintages.of(rows) for key, rows in readings.items()}


async def known_future(
    session: AsyncSession,
    dataset_id: uuid.UUID,
    names: Sequence[str],
    issued_at: datetime,
    key: str = TOTAL_KEY,
) -> KnownFuture | None:
    if not names:
        return None
    found = {
        name: (await vintages(session, dataset_id, name, keys=[key], issued_at=issued_at)).get(
            key, Vintages.of([])
        )
        for name in names
    }
    return KnownFuture(vintages=found, issued_at=issued_at)
