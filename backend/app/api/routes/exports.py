from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, Query
from starlette.responses import FileResponse

from app.api.deps import SessionDep
from app.core.errors import NotFoundError
from app.core.storage import file_exists
from app.models.entities import ExportJob
from app.models.enums import ExportFormat, ExportStatus
from app.reporting import exporter
from app.services import artifact_service, forecast_service

router = APIRouter(prefix="/exports", tags=["exports"])


@router.get(
    "/{forecast_id}",
    summary="Export a forecast run",
    response_class=FileResponse,
)
async def export_forecast(
    forecast_id: uuid.UUID,
    session: SessionDep,
    format: ExportFormat = Query(
        default=ExportFormat.CSV,
        description="csv to keep working on the numbers, pdf to circulate them.",
    ),
) -> FileResponse:
    run = await forecast_service.get_run(session, forecast_id)
    job = await exporter.create_export(session, forecast_id, format)

    if not job.file_path or not await file_exists(job.file_path):
        raise NotFoundError("The export file could not be found after generation.")

    await session.commit()

    return FileResponse(
        path=job.file_path,
        media_type=exporter.export_media_type(format),
        filename=exporter.export_filename(run, format),
        headers=_issued(job),
    )


@router.get(
    "/files/{export_id}",
    summary="Fetch an export exactly as it was issued",
    description=(
        "Every export is kept under its id and the SHA-256 of its bytes. This returns the same "
        "file, restored from the bucket when this instance no longer has it, and refuses one "
        "whose bytes no longer match what was issued."
    ),
    response_class=FileResponse,
)
async def issued_export(export_id: uuid.UUID, session: SessionDep) -> FileResponse:
    job = await session.get(ExportJob, export_id)
    if (
        job is None
        or job.status is not ExportStatus.READY
        or not job.file_path
        or not job.content_sha256
    ):
        raise NotFoundError("No issued export has that id.")
    run = await forecast_service.get_run(session, job.run_id)

    if not await artifact_service.restore(Path(job.file_path), job.content_sha256):
        raise NotFoundError(
            "This export's file is gone, or no longer matches what was issued, and the bucket "
            "has no copy of it."
        )
    return FileResponse(
        path=job.file_path,
        media_type=exporter.export_media_type(job.format),
        filename=exporter.export_filename(run, job.format),
        headers=_issued(job),
    )


def _issued(job: ExportJob) -> dict[str, str]:
    return {"X-Export-Id": str(job.id), "X-Content-SHA256": job.content_sha256 or ""}
