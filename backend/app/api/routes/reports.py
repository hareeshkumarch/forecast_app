from __future__ import annotations

import uuid

from fastapi import APIRouter, Query
from starlette.background import BackgroundTask
from starlette.responses import FileResponse

from app.api.deps import SessionDep
from app.core.storage import remove_file
from app.models.enums import ExportFormat
from app.reporting import combined, exporter
from app.schemas.forecast import CombinedMeasureRead, CombinedReportRead, CombinedValidationRead

router = APIRouter(prefix="/reports", tags=["exports"])

BatchQuery = Query(default=None, description="Combine the latest run of every measure in a batch.")
RunsQuery = Query(
    default=[],
    max_length=combined.MAX_COMBINED_RUNS,
    description="Combine these runs, in this order, instead of a batch.",
)


def _read(report: combined.CombinedReport) -> CombinedReportRead:
    reference = report.reference
    return CombinedReportRead(
        title=report.title,
        batch_id=report.batch_id,
        frequency=None if reference is None else reference.frequency,
        group_by=[] if reference is None else list(reference.group_by or []),
        measures=[
            CombinedMeasureRead(
                measure=measure.measure,
                unit=measure.unit,
                label=measure.label,
                inclusion=measure.inclusion.value,
                reason=measure.reason,
                run_id=None if measure.run is None else measure.run.id,
                run_name=None if measure.run is None else measure.run.name,
                status=None if measure.run is None else measure.run.status,
                validation=(
                    None
                    if measure.validation is None
                    else CombinedValidationRead(
                        grade=measure.validation.grade.value,
                        basis=measure.validation.basis.value,
                        accuracy=measure.validation.accuracy,
                        scored_through=measure.validation.scored_through,
                        summary=measure.validation.summary,
                    )
                ),
            )
            for measure in report.measures
        ],
    )


@router.get(
    "/combined",
    response_model=CombinedReportRead,
    summary="Preview a planning report that combines several runs",
    description=(
        "Lists each measure with its unit and validation, and says which runs are left out "
        "because they have not finished or do not share the report's time step and breakdown."
    ),
)
async def preview_combined(
    session: SessionDep,
    batch_id: uuid.UUID | None = BatchQuery,
    run_ids: list[uuid.UUID] = RunsQuery,
) -> CombinedReportRead:
    return _read(await combined.combine(session, batch_id=batch_id, run_ids=run_ids))


@router.get(
    "/combined/export",
    summary="Export a planning report that combines several runs",
    response_class=FileResponse,
)
async def export_combined(
    session: SessionDep,
    batch_id: uuid.UUID | None = BatchQuery,
    run_ids: list[uuid.UUID] = RunsQuery,
    format: ExportFormat = Query(
        default=ExportFormat.CSV,
        description="csv to keep working on the numbers, pdf to circulate them.",
    ),
) -> FileResponse:
    report = await combined.combine(session, batch_id=batch_id, run_ids=run_ids)
    path = await combined.export(session, report, format)
    return FileResponse(
        path=path,
        media_type=exporter.export_media_type(format),
        filename=combined.combined_filename(report, format),
        background=BackgroundTask(remove_file, path),
    )
