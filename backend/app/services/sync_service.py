from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

import polars as pl
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.registry import build_adapter
from app.core.config import settings
from app.core.errors import AppError, ConflictError, ConnectorError, NotFoundError, ValidationError
from app.core.logging import get_logger
from app.database.base import utcnow
from app.database.session import session_scope
from app.datasets.profiler import profile_frame
from app.models.entities import Connector, ConnectorSync, Dataset, DatasetVersion, SyncAttempt
from app.models.enums import ConnectorStatus, SyncMode, SyncOutcome, SyncState
from app.services import connector_service, dataset_service, lineage_service, workspace_service
from app.services.job_runner import as_utc

logger = get_logger(__name__)

LEASE = timedelta(minutes=30)
FIRST_RETRY = timedelta(minutes=5)
ATTEMPTS_SHOWN = 50


@dataclass(frozen=True, slots=True)
class SyncPlan:
    interval_minutes: int | None
    cursor_column: str | None

    def check(self, columns: list[str]) -> None:
        if self.cursor_column and self.cursor_column not in columns:
            raise ValidationError(
                f"'{self.cursor_column}' is not a column of this source, so it cannot mark "
                "which rows are new.",
                detail={"available_columns": sorted(columns)},
            )


@dataclass(slots=True)
class Merge:
    frame: pl.DataFrame | None
    rows_fetched: int
    cursor_to: str | None
    review: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Pulled:
    outcome: SyncOutcome
    rows_fetched: int = 0
    rows_total: int | None = None
    cursor_to: str | None = None
    version: DatasetVersion | None = None
    message: str | None = None
    cursor_gone: bool = False


@dataclass(frozen=True, slots=True)
class SyncRow:
    sync: ConnectorSync
    dataset_name: str
    connector_name: str

    @property
    def running(self) -> bool:
        started = self.sync.running_since
        return started is not None and as_utc(started) > utcnow() - LEASE


async def follow(
    session: AsyncSession,
    connector: Connector,
    dataset: Dataset,
    plan: SyncPlan,
    *,
    schema: str | None,
    table: str | None,
    query: str | None,
    row_limit: int,
    created_by_user_id: uuid.UUID | None,
) -> ConnectorSync:
    cursor_value = None
    if plan.cursor_column:
        path = dataset.parquet_path or ""
        plan.check(list(await asyncio.to_thread(pl.read_parquet_schema, path)))
        stored = await asyncio.to_thread(pl.read_parquet, path, columns=[plan.cursor_column])
        cursor_value = _cursor_text(stored[plan.cursor_column].max())

    now = utcnow()
    sync = ConnectorSync(
        connector_id=connector.id,
        dataset_id=dataset.id,
        created_by_user_id=created_by_user_id,
        schema_name=schema,
        table_name=table,
        query=query,
        row_limit=row_limit,
        cursor_column=plan.cursor_column,
        cursor_value=cursor_value,
        interval_minutes=plan.interval_minutes,
        next_run_at=_next_run(now, plan.interval_minutes),
        state=SyncState.HEALTHY,
        consecutive_failures=0,
        last_attempt_at=now,
        last_success_at=now,
    )
    session.add(sync)
    await session.flush()

    version = await lineage_service.current_version(session, dataset)
    session.add(
        SyncAttempt(
            sync_id=sync.id,
            started_at=now,
            finished_at=now,
            mode=SyncMode.INITIAL,
            outcome=SyncOutcome.PUBLISHED,
            rows_fetched=dataset.row_count,
            rows_total=dataset.row_count,
            cursor_to=cursor_value,
            version_id=None if version is None else version.id,
        )
    )
    await session.flush()
    return sync


async def list_syncs(
    session: AsyncSession, *, connector_id: uuid.UUID | None = None
) -> list[SyncRow]:
    statement = (
        select(ConnectorSync, Dataset.name, Connector.name)
        .join(Dataset, Dataset.id == ConnectorSync.dataset_id)
        .join(Connector, Connector.id == ConnectorSync.connector_id)
        .order_by(ConnectorSync.created_at.desc())
    )
    if connector_id is not None:
        statement = statement.where(ConnectorSync.connector_id == connector_id)
    rows = await session.execute(statement)
    return [
        SyncRow(sync, dataset_name, connector_name) for sync, dataset_name, connector_name in rows
    ]


async def get_sync(session: AsyncSession, sync_id: uuid.UUID) -> ConnectorSync:
    sync = await session.get(ConnectorSync, sync_id, populate_existing=True)
    if sync is None:
        raise NotFoundError(f"Sync {sync_id} not found.")
    return sync


async def get_row(session: AsyncSession, sync_id: uuid.UUID) -> SyncRow:
    sync = await get_sync(session, sync_id)
    dataset = await session.get(Dataset, sync.dataset_id)
    connector = await session.get(Connector, sync.connector_id)
    return SyncRow(sync, dataset.name if dataset else "", connector.name if connector else "")


async def attempts_of(session: AsyncSession, sync_id: uuid.UUID) -> list[SyncAttempt]:
    await get_sync(session, sync_id)
    return list(
        await session.scalars(
            select(SyncAttempt)
            .where(SyncAttempt.sync_id == sync_id)
            .order_by(SyncAttempt.started_at.desc())
            .limit(ATTEMPTS_SHOWN)
        )
    )


async def update_sync(
    session: AsyncSession, sync_id: uuid.UUID, changes: Mapping[str, Any]
) -> ConnectorSync:
    sync = await get_sync(session, sync_id)
    cursor_column = changes.get("cursor_column", sync.cursor_column)
    if cursor_column != sync.cursor_column:
        if cursor_column is not None:
            dataset = await dataset_service.get_dataset(session, sync.dataset_id)
            SyncPlan(None, cursor_column).check([column.name for column in dataset.columns])
        sync.cursor_column = cursor_column
        sync.cursor_value = None
    if changes.get("row_limit") is not None:
        sync.row_limit = changes["row_limit"]
    if "interval_minutes" in changes:
        sync.interval_minutes = changes["interval_minutes"]
        sync.next_run_at = _next_run(utcnow(), sync.interval_minutes)
    await session.flush()
    return sync


async def stop_sync(session: AsyncSession, sync_id: uuid.UUID) -> None:
    sync = await get_sync(session, sync_id)
    await session.delete(sync)
    await session.flush()


async def run_now(
    sync_id: uuid.UUID,
    *,
    mode: SyncMode = SyncMode.MANUAL,
    since: str | None = None,
    full: bool = False,
    accept_schema: bool = False,
) -> SyncAttempt:
    started = utcnow()
    async with session_scope() as session:
        sync = await get_sync(session, sync_id)
        if since is not None:
            await _check_since(session, sync, since)
        claimed = await session.execute(
            update(ConnectorSync)
            .where(ConnectorSync.id == sync_id)
            .where(
                or_(
                    ConnectorSync.running_since.is_(None),
                    ConnectorSync.running_since < started - LEASE,
                )
            )
            .values(running_since=started)
            .execution_options(synchronize_session=False)
        )
    if not claimed.rowcount:  # type: ignore[attr-defined]
        raise ConflictError("This sync is already running. Wait for it to finish.")

    try:
        async with session_scope() as session:
            return await _attempt(
                session,
                sync_id,
                mode=mode,
                started=started,
                since=since,
                full=full,
                accept_schema=accept_schema,
            )
    except BaseException:
        async with session_scope() as session:
            await session.execute(
                update(ConnectorSync)
                .where(ConnectorSync.id == sync_id)
                .values(running_since=None)
                .execution_options(synchronize_session=False)
            )
        raise


async def run_due() -> int:
    now = utcnow()
    async with session_scope() as session:
        due = list(
            await session.scalars(
                select(ConnectorSync.id)
                .where(ConnectorSync.interval_minutes.is_not(None))
                .where(ConnectorSync.next_run_at <= now)
                .where(ConnectorSync.state != SyncState.NEEDS_REVIEW)
                .order_by(ConnectorSync.next_run_at)
                .limit(settings.connector_sync_batch)
            )
        )

    ran = 0
    for sync_id in due:
        with contextlib.suppress(ConflictError, NotFoundError):
            await run_now(sync_id, mode=SyncMode.SCHEDULED)
            ran += 1
    return ran


async def _check_since(session: AsyncSession, sync: ConnectorSync, since: str) -> None:
    if not sync.cursor_column:
        raise ValidationError(
            "This sync has no cursor column, so every sync already reloads the whole source. "
            "Run a full backfill instead."
        )
    dataset = await dataset_service.get_dataset(session, sync.dataset_id)
    schema = await asyncio.to_thread(pl.read_parquet_schema, dataset.parquet_path or "")
    try:
        _as_cursor(since, schema.get(sync.cursor_column), sync.cursor_column)
    except ConnectorError as exc:
        raise ValidationError(
            f"'{since}' cannot be compared with the cursor column '{sync.cursor_column}'."
        ) from exc


async def _attempt(
    session: AsyncSession,
    sync_id: uuid.UUID,
    *,
    mode: SyncMode,
    started: datetime,
    since: str | None,
    full: bool,
    accept_schema: bool,
) -> SyncAttempt:
    sync = await get_sync(session, sync_id)
    if accept_schema or full or not sync.cursor_column:
        bound = None
    else:
        bound = since if since is not None else sync.cursor_value

    try:
        async with session.begin_nested():
            pulled = await _pull(
                session, sync, bound=bound, accept_schema=accept_schema, backfill=since is not None
            )
    except AppError as exc:
        pulled = Pulled(SyncOutcome.FAILED, message=exc.message)
    except Exception as exc:
        logger.warning("Sync %s failed", sync_id, exc_info=True)
        pulled = Pulled(SyncOutcome.FAILED, message=f"The sync stopped unexpectedly: {exc}")

    now = utcnow()
    attempt = SyncAttempt(
        sync_id=sync.id,
        started_at=started,
        finished_at=now,
        mode=mode,
        outcome=pulled.outcome,
        rows_fetched=pulled.rows_fetched,
        rows_total=pulled.rows_total,
        cursor_from=bound,
        cursor_to=pulled.cursor_to,
        version_id=None if pulled.version is None else pulled.version.id,
        message=pulled.message,
    )
    session.add(attempt)
    _settle(sync, pulled, now)
    await session.flush()
    return attempt


def _settle(sync: ConnectorSync, pulled: Pulled, now: datetime) -> None:
    sync.running_since = None
    sync.last_attempt_at = now

    if pulled.outcome is SyncOutcome.FAILED:
        sync.consecutive_failures += 1
        sync.state = SyncState.FAILING
        sync.last_error = pulled.message
        sync.next_run_at = _retry_at(now, sync.interval_minutes, sync.consecutive_failures)
        return

    sync.next_run_at = _next_run(now, sync.interval_minutes)
    if pulled.outcome is SyncOutcome.NEEDS_REVIEW:
        sync.state = SyncState.NEEDS_REVIEW
        sync.review_reason = pulled.message
        return

    sync.state = SyncState.HEALTHY
    sync.consecutive_failures = 0
    sync.last_error = None
    sync.review_reason = None
    sync.last_success_at = now
    if pulled.cursor_gone:
        sync.cursor_column = sync.cursor_value = None
    elif pulled.cursor_to is not None:
        sync.cursor_value = pulled.cursor_to


async def _pull(
    session: AsyncSession,
    sync: ConnectorSync,
    *,
    bound: str | None,
    accept_schema: bool,
    backfill: bool,
) -> Pulled:
    connector = await connector_service.get_connector(session, sync.connector_id)
    adapter = build_adapter(
        connector.type, connector.config or {}, connector_service.load_credentials(connector)
    )
    if not adapter.supports_import:
        raise ConnectorError(
            f"{adapter.display_name} is not configured for import in this deployment."
        )

    if sync.cursor_column:
        incoming = await asyncio.to_thread(
            adapter.fetch_after,
            schema=sync.schema_name,
            table=sync.table_name,
            query=sync.query,
            limit=sync.row_limit + 1,
            cursor_column=sync.cursor_column,
            after=bound,
        )
    else:
        incoming = await asyncio.to_thread(
            adapter.fetch,
            schema=sync.schema_name,
            table=sync.table_name,
            query=sync.query,
            limit=sync.row_limit + 1,
        )

    more = incoming.height > sync.row_limit
    if more:
        if not (
            sync.cursor_column
            and bound is not None
            and not backfill
            and adapter.supports_cursor_paging
        ):
            raise ConnectorError(
                "The source exceeds the row limit. Increase it or narrow the source and retry. "
                "The stored dataset was preserved."
            )
        incoming = await asyncio.to_thread(
            _complete_page, incoming, sync.cursor_column, sync.row_limit
        )

    dataset = await dataset_service.get_dataset(session, sync.dataset_id)
    merge = await asyncio.to_thread(
        _merge,
        dataset.parquet_path or "",
        incoming,
        required=_required(dataset, sync.cursor_column),
        cursor=sync.cursor_column,
        bound=bound,
        backfill=backfill,
        strict=not accept_schema,
    )
    if more:
        merge.notes.append("The fetch reached the row limit; the next sync picks up the rest.")

    if merge.review:
        return Pulled(
            SyncOutcome.NEEDS_REVIEW,
            rows_fetched=merge.rows_fetched,
            message=" ".join([*merge.review, *merge.notes]),
        )
    if merge.frame is None:
        return Pulled(
            SyncOutcome.UNCHANGED,
            rows_fetched=merge.rows_fetched,
            rows_total=dataset.row_count,
            cursor_to=merge.cursor_to,
            message=" ".join(merge.notes) or None,
        )

    version = await dataset_service.publish_frame(
        session, dataset, merge.frame, remap=accept_schema
    )
    connector.status = ConnectorStatus.CONNECTED
    connector.last_tested_at = utcnow()
    connector.last_error = None
    return Pulled(
        SyncOutcome.PUBLISHED,
        rows_fetched=merge.rows_fetched,
        rows_total=dataset.row_count,
        cursor_to=merge.cursor_to,
        version=version,
        message=" ".join(merge.notes) or None,
        cursor_gone=sync.cursor_column is not None
        and sync.cursor_column not in {column.name for column in dataset.columns},
    )


def _required(dataset: Dataset, cursor: str | None) -> dict[str, str]:
    saved = dataset.run_defaults or {}
    required: dict[str, str] = {}
    for name in dataset_service.names_in(saved.get("drivers")):
        required[name] = "driver"
    for name in dataset_service.names_in(saved.get("group_by")):
        required[name] = "series key"
    if cursor:
        required[cursor] = "cursor column"
    if dataset.target_column:
        required[dataset.target_column] = "target"
    if dataset.time_column:
        required[dataset.time_column] = "date column"
    return required


def _complete_page(frame: pl.DataFrame, cursor: str, limit: int) -> pl.DataFrame:
    page = frame.head(limit)
    if frame[cursor][limit - 1] == frame[cursor][limit]:
        page = page.filter(pl.col(cursor) != frame[cursor][limit])
    if page.is_empty():
        raise ConnectorError(
            "More rows share one cursor value than the row limit allows. Increase the row limit "
            "or use a more precise cursor. The cursor has not advanced."
        )
    return page


def _merge(
    existing_path: str,
    incoming: pl.DataFrame,
    *,
    required: dict[str, str],
    cursor: str | None,
    bound: str | None,
    backfill: bool,
    strict: bool,
) -> Merge:
    schema = pl.read_parquet_schema(existing_path)
    fresh = incoming
    replaced = 0
    typed_increment = (
        cursor is not None
        and bound is not None
        and cursor in schema
        and (schema[cursor].is_numeric() or schema[cursor].is_temporal())
        and incoming.schema == schema
    )
    if incoming.height and not typed_increment:
        profile = profile_frame(incoming)
        fresh = profile.normalised if profile.normalised is not None else incoming

    review = _drift(schema, fresh, required)
    notes = _changes(list(schema), fresh.columns)
    if review and strict:
        return Merge(None, fresh.height, None, review=review, notes=notes)
    if review:
        notes = [*review, *notes, "Published with the new schema; check the dataset's mapping."]

    if cursor is None or bound is None:
        if not fresh.height:
            raise ConnectorError("The source returned no rows.")
        merged = fresh
        existing = pl.read_parquet(existing_path)
    else:
        limit = _as_cursor(bound, schema.get(cursor), cursor)
        if fresh.height and not backfill:
            fresh, replaced = _new_rows(existing_path, fresh, cursor, limit)
        elif fresh.height:
            fresh = fresh.filter(pl.col(cursor) > limit)
        if not backfill and not fresh.height:
            return Merge(None, 0, bound, notes=notes)
        existing = pl.read_parquet(existing_path)
        kept = existing
        if replaced:
            kept = existing.filter((pl.col(cursor) != limit) | pl.col(cursor).is_null())
        elif backfill:
            keys = [cursor, *(name for name, role in required.items() if role == "series key")]
            previous = existing.select(keys).filter(pl.col(cursor) > limit)
            if previous.height:
                if _loses_rows(previous, fresh.select(keys)):
                    raise ConnectorError(
                        "This backfill would remove stored rows. Check the source or run a full "
                        "reload if those deletions are intended."
                    )
                kept = existing.filter((pl.col(cursor) <= limit) | pl.col(cursor).is_null())
            elif not fresh.height:
                return Merge(None, 0, _cursor_text(existing[cursor].max()), notes=notes)
        merged = pl.concat([kept, fresh], how="diagonal_relaxed")

    cursor_to = _cursor_text(merged[cursor].max()) if cursor in merged.columns else None
    if _same(merged, existing):
        return Merge(None, fresh.height, cursor_to, notes=notes)
    return Merge(merged, fresh.height - replaced, cursor_to, notes=notes)


def _family(dtype: pl.DataType | None) -> str | None:
    if dtype is None:
        return None
    if dtype == pl.Null:
        return "empty"
    if dtype.is_temporal():
        return "date"
    if dtype == pl.Boolean:
        return "true/false"
    if dtype.is_numeric():
        return "numeric"
    return "text"


def _drift(
    schema: Mapping[str, pl.DataType], fresh: pl.DataFrame, required: dict[str, str]
) -> list[str]:
    problems: list[str] = []
    for name, label in required.items():
        if name not in fresh.columns:
            problems.append(f"The {label} '{name}' is no longer in the source.")
            continue
        was, now = _family(schema.get(name)), _family(fresh.schema[name])
        if was is not None and now != "empty" and was != now:
            problems.append(f"The {label} '{name}' now holds {now} values instead of {was}.")
    return problems


def _changes(stored: list[str], fresh: list[str]) -> list[str]:
    added = [name for name in fresh if name not in stored]
    removed = [name for name in stored if name not in fresh]
    notes = []
    if added:
        notes.append(f"New in the source: {', '.join(added)}.")
    if removed:
        notes.append(f"No longer in the source: {', '.join(removed)}.")
    return notes


def _new_rows(
    path: str, fresh: pl.DataFrame, cursor: str, limit: pl.Expr
) -> tuple[pl.DataFrame, int]:
    newer = fresh.filter(pl.col(cursor) > limit)
    boundary = fresh.filter(pl.col(cursor) == limit)
    if boundary.is_empty():
        return newer, 0
    stored = pl.scan_parquet(path).filter(pl.col(cursor) == limit)
    count = stored.select(pl.len()).collect().item()
    if boundary.height <= count:
        return newer, 0

    old = stored.collect()
    if set(old.columns) != set(boundary.columns):
        raise ConnectorError("The last cursor group grew and its columns changed. Run a backfill.")
    if _loses_rows(old, boundary.select(old.columns)):
        raise ConnectorError("Stored rows changed at the last cursor value. Run a backfill.")
    return fresh.filter(pl.col(cursor) >= limit), count


def _loses_rows(previous: pl.DataFrame, fresh: pl.DataFrame) -> bool:
    if fresh.height < previous.height:
        return True
    changes = pl.concat(
        [
            previous.select(pl.struct(pl.all()).alias("key"), pl.lit(-1).alias("delta")),
            fresh.select(pl.struct(pl.all()).alias("key"), pl.lit(1).alias("delta")),
        ],
        how="vertical_relaxed",
    )
    counts = changes.group_by("key").agg(pl.col("delta").sum())
    return bool((counts["delta"] < 0).any())


def _as_cursor(text: str, dtype: pl.DataType | None, column: str) -> pl.Expr:
    value = None
    if dtype is not None:
        with contextlib.suppress(pl.exceptions.PolarsError):
            value = _parsed(text, dtype)[0]
    if value is None:
        raise ConnectorError(
            f"The cursor '{text}' cannot be compared with the '{column}' column. Run a full "
            "backfill to start the cursor again."
        )
    return pl.lit(value, dtype=dtype)


def _parsed(text: str, dtype: pl.DataType) -> pl.Series:
    series = pl.Series([text])
    if not isinstance(dtype, pl.Datetime):
        return series.cast(dtype)
    stamps = series.str.to_datetime(time_unit=dtype.time_unit)
    if isinstance(stamps.dtype, pl.Datetime) and stamps.dtype.time_zone is not None:
        stamps = stamps.dt.convert_time_zone(dtype.time_zone or "UTC")
    return stamps.dt.replace_time_zone(dtype.time_zone)


def _cursor_text(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _same(merged: pl.DataFrame, existing: pl.DataFrame) -> bool:
    if merged.schema != existing.schema or merged.height != existing.height:
        return False
    if merged.equals(existing):
        return True
    try:
        return merged.sort(merged.columns, nulls_last=True).equals(
            existing.sort(existing.columns, nulls_last=True)
        )
    except pl.exceptions.PolarsError:
        return False


def _next_run(now: datetime, interval_minutes: int | None) -> datetime | None:
    return None if interval_minutes is None else now + timedelta(minutes=interval_minutes)


def _retry_at(now: datetime, interval_minutes: int | None, failures: int) -> datetime | None:
    if interval_minutes is None:
        return None
    backoff = FIRST_RETRY * 2 ** min(failures - 1, 16)
    return now + min(backoff, timedelta(minutes=interval_minutes))


class SyncScheduler:
    def __init__(self) -> None:
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is not None or not settings.connector_sync_enabled:
            return
        self._task = asyncio.create_task(self._run(), name="connector-sync")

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
                ran = sum(await workspace_service.across(run_due))
                if ran:
                    logger.info("Ran %d scheduled connector sync(s).", ran)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning(
                    "Running scheduled connector syncs failed; will try again", exc_info=True
                )
            await asyncio.sleep(settings.connector_sync_seconds)


sync_scheduler = SyncScheduler()
