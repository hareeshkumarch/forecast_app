from __future__ import annotations

import asyncio
import copy
import hashlib
import uuid
from pathlib import Path

import polars as pl
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import mapping_cache
from app.core.errors import NotFoundError, ValidationError
from app.models.entities import Dataset, SchemaMapping
from app.models.enums import ColumnKind
from app.schema.canonical import CanonicalConfig, to_canonical
from app.schema.contract import SOURCE_OVERRIDE, MappingProposal
from app.schema.coverage import (
    DEFAULT_MAX_PERIODS,
    DEFAULT_MAX_SERIES,
    CoverageMatrix,
    coverage_matrix,
)
from app.schema.recall import MAX_CONSIDERED, Recall, StoredMapping, recall
from app.schema.resolve import apply_override, fingerprint_of, prepare, propose
from app.schema.validation import ValidationReport, validate_canonical
from app.services import dataset_service, lineage_service


async def proposal_for(
    session: AsyncSession, dataset_id: uuid.UUID, *, use_memory: bool = True
) -> MappingProposal:
    dataset = await dataset_service.get_dataset(session, dataset_id)
    stamp = await asyncio.to_thread(_stamp, dataset)
    remembered = await _remembered_by_columns(session, dataset) if use_memory else None

    async def work() -> MappingProposal:
        frame = await asyncio.to_thread(_read_frame, dataset)
        proposal, _ = await asyncio.to_thread(propose, frame, remembered=remembered)
        return proposal

    cached = await mapping_cache.get_or_set(f"proposal:{stamp}:{_digest(remembered)}", work)
    return copy.deepcopy(cached)  # type: ignore[no-any-return]


async def report_for(
    session: AsyncSession, dataset_id: uuid.UUID, proposal: MappingProposal
) -> ValidationReport:
    frame = await _frame_of(session, dataset_id)
    working, _, _ = await asyncio.to_thread(prepare, frame)
    config = CanonicalConfig.from_proposal(proposal)
    canonical = await asyncio.to_thread(to_canonical, working, config)
    return await asyncio.to_thread(
        validate_canonical, canonical, frequency=config.frequency, covariates=config.covariates
    )


async def coverage_for(
    session: AsyncSession,
    dataset_id: uuid.UUID,
    *,
    max_series: int = DEFAULT_MAX_SERIES,
    max_periods: int = DEFAULT_MAX_PERIODS,
) -> CoverageMatrix:
    dataset = await dataset_service.get_dataset(session, dataset_id)
    stamp = await asyncio.to_thread(_stamp, dataset)
    remembered = await _remembered_by_columns(session, dataset)

    async def work() -> CoverageMatrix:
        frame = await asyncio.to_thread(_read_frame, dataset)
        proposal, working = await asyncio.to_thread(propose, frame, remembered=remembered)

        config = CanonicalConfig.from_proposal(proposal)
        canonical = await asyncio.to_thread(to_canonical, working, config)
        report = await asyncio.to_thread(
            validate_canonical, canonical, frequency=config.frequency, covariates=config.covariates
        )
        return await asyncio.to_thread(
            coverage_matrix,
            canonical,
            report,
            covariates=config.covariates,
            max_series=max_series,
            max_periods=max_periods,
        )

    key = f"coverage:{stamp}:{_digest(remembered)}:{max_series}:{max_periods}"
    return await mapping_cache.get_or_set(key, work)  # type: ignore[no-any-return]


async def accept(
    session: AsyncSession, dataset_id: uuid.UUID, override: dict[str, object]
) -> MappingProposal:
    frame = await _frame_of(session, dataset_id)
    proposal, _ = await asyncio.to_thread(propose, frame)
    apply_override(proposal, override, source=SOURCE_OVERRIDE)

    if not proposal.complete:
        raise ValidationError(
            "An accepted mapping needs both a date column and a target column.",
            detail={"code": "incomplete_mapping", "mapping": proposal.as_dict()},
        )

    named = [
        name
        for name in (
            proposal.date_col,
            proposal.target_col,
            *proposal.series_keys,
            *proposal.covariates,
        )
        if name is not None
    ]
    unknown = [name for name in named if name not in frame.columns]
    if unknown:
        raise ValidationError(
            f"The mapping names column(s) this dataset does not have: {', '.join(unknown)}.",
            detail={"code": "unknown_column", "columns": unknown},
        )

    dataset = await dataset_service.get_dataset(session, dataset_id)
    _require_roles(proposal, {column.name: column.kind for column in dataset.columns})

    await remember(session, proposal, frame, dataset_id=dataset_id)

    dataset.time_column = proposal.date_col
    dataset.target_column = proposal.target_col
    if proposal.frequency is not None:
        dataset.frequency = proposal.frequency
    dataset.run_defaults = dataset_service.run_defaults_from(proposal.as_dict())
    await session.flush()
    await lineage_service.current_version(session, dataset)

    return proposal


def _require_roles(proposal: MappingProposal, kinds: dict[str, ColumnKind]) -> None:
    dataset_service.require_kind(kinds, proposal.date_col, ColumnKind.DATE, "date")
    dataset_service.require_kind(kinds, proposal.target_col, ColumnKind.NUMERIC, "target")
    for name in proposal.covariates:
        dataset_service.require_kind(kinds, name, ColumnKind.NUMERIC, "covariate")


async def remember(
    session: AsyncSession,
    proposal: MappingProposal,
    frame: pl.DataFrame,
    *,
    dataset_id: uuid.UUID | None = None,
) -> SchemaMapping:
    stored = await session.scalar(
        select(SchemaMapping).where(SchemaMapping.fingerprint == proposal.fingerprint)
    )
    if stored is None:
        stored = SchemaMapping(fingerprint=proposal.fingerprint)
        session.add(stored)

    stored.date_col = str(proposal.date_col)
    stored.target_col = str(proposal.target_col)
    stored.series_keys = list(proposal.series_keys)
    stored.covariates = list(proposal.covariates)
    stored.frequency = proposal.frequency
    stored.aggregation = proposal.aggregation
    stored.columns = {name: str(dtype) for name, dtype in frame.schema.items()}
    stored.accepted_from_dataset_id = dataset_id
    await session.flush()
    return stored


async def remembered_for(session: AsyncSession, frame: pl.DataFrame) -> Recall | None:
    return await _remembered(session, frame)


async def _remembered(session: AsyncSession, frame: pl.DataFrame) -> Recall | None:
    columns = {name: str(dtype) for name, dtype in frame.schema.items()}
    fingerprint = fingerprint_of(frame)

    exact = await session.scalar(
        select(SchemaMapping).where(SchemaMapping.fingerprint == fingerprint)
    )
    rows = [exact] if exact is not None else []
    if exact is None:
        rows = list(
            await session.scalars(
                select(SchemaMapping)
                .order_by(SchemaMapping.updated_at.desc())
                .limit(MAX_CONSIDERED)
            )
        )

    return recall(
        [
            StoredMapping(
                fingerprint=row.fingerprint,
                date_col=row.date_col,
                target_col=row.target_col,
                series_keys=list(row.series_keys or []),
                covariates=list(row.covariates or []),
                frequency=row.frequency,
                aggregation=row.aggregation,
                columns=dict(row.columns or {}),
            )
            for row in rows
        ],
        fingerprint=fingerprint,
        columns=columns,
    )


async def _frame_of(session: AsyncSession, dataset_id: uuid.UUID) -> pl.DataFrame:
    dataset = await dataset_service.get_dataset(session, dataset_id)
    return await asyncio.to_thread(_read_frame, dataset)


def _stored_table(dataset: Dataset) -> Path:
    path = Path(dataset.parquet_path or "")
    if not dataset.parquet_path or not path.exists():
        raise NotFoundError(f"Dataset {dataset.id} has no stored table to map.")
    return path


def _read_frame(dataset: Dataset) -> pl.DataFrame:
    return pl.read_parquet(_stored_table(dataset))


def _stamp(dataset: Dataset) -> str:
    # Names the stored table as it stands. A re-upload, a sync or any rewrite of the file
    # changes it, so nothing cached under an older stamp can be served for the new data.
    stat = _stored_table(dataset).stat()
    return f"{dataset.id}:{dataset.content_sha256}:{stat.st_mtime_ns}:{stat.st_size}"


def _columns_only(dataset: Dataset) -> pl.DataFrame:
    return pl.DataFrame(schema=pl.read_parquet_schema(_stored_table(dataset)))


async def _remembered_by_columns(session: AsyncSession, dataset: Dataset) -> Recall | None:
    # What is remembered depends on the column names and types alone, which the file's footer
    # gives without reading a row.
    return await _remembered(session, await asyncio.to_thread(_columns_only, dataset))


def _digest(remembered: Recall | None) -> str:
    return hashlib.sha256(repr(remembered).encode()).hexdigest()[:16]
