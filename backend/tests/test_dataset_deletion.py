from __future__ import annotations

import uuid
from datetime import date
from pathlib import Path

import pytest
from dateutil.relativedelta import relativedelta
from httpx import AsyncClient
from sqlalchemy import select

from app.core.config import settings
from app.database.session import session_scope
from app.models.entities import Dataset, ExportJob, ForecastRun
from app.models.enums import ExportFormat, ExportStatus, RunStatus
from app.services import dataset_service, forecast_service


async def _upload(client: AsyncClient, name: str) -> uuid.UUID:
    rows = ["month,revenue"] + [
        f"{date(2021, 1, 1) + relativedelta(months=index):%Y-%m-%d},{100 + index}"
        for index in range(36)
    ]
    response = await client.post(
        "/api/datasets/upload",
        files={"file": (f"{name}.csv", "\n".join(rows).encode(), "text/csv")},
    )
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["dataset"]["id"])


async def _files_of(dataset_id: uuid.UUID) -> list[Path]:
    async with session_scope() as session:
        dataset = await dataset_service.get_dataset(session, dataset_id)
        return [Path(path) for path in (dataset.parquet_path, dataset.raw_path) if path]


async def _run(dataset_id: uuid.UUID, status: RunStatus, **fields) -> uuid.UUID:
    async with session_scope() as session:
        run = await forecast_service.create_run(session, dataset_id=dataset_id, horizon=3)
        run.status = status
        for key, value in fields.items():
            setattr(run, key, value)
        return run.id


async def _export(run_id: uuid.UUID) -> Path:
    settings.ensure_directories()
    path = settings.exports_dir / f"{run_id}.csv"
    path.write_text("series,period\n", encoding="utf-8")
    async with session_scope() as session:
        session.add(
            ExportJob(
                run_id=run_id,
                format=ExportFormat.CSV,
                status=ExportStatus.READY,
                file_path=str(path),
            )
        )
    return path


async def _exists(model, row_id: uuid.UUID) -> bool:
    async with session_scope() as session:
        return await session.scalar(select(model.id).where(model.id == row_id)) is not None


@pytest.mark.parametrize("status", [RunStatus.PENDING, RunStatus.RUNNING])
async def test_a_dataset_with_an_active_run_is_not_deleted(client, status) -> None:
    dataset_id = await _upload(client, "busy")
    files = await _files_of(dataset_id)
    run_id = await _run(dataset_id, status)

    for confirm in ("false", "true"):
        response = await client.delete(f"/api/datasets/{dataset_id}", params={"confirm": confirm})
        assert response.status_code == 409, response.text
        assert response.json()["error"]["detail"]["active_runs"] == 1

    assert await _exists(Dataset, dataset_id)
    assert await _exists(ForecastRun, run_id)
    assert all(path.exists() for path in files)


async def test_completed_forecasts_need_confirmation_and_then_go_with_their_files(
    client,
) -> None:
    dataset_id = await _upload(client, "finished")
    files = await _files_of(dataset_id)
    run_id = await _run(dataset_id, RunStatus.COMPLETED)
    export = await _export(run_id)

    refused = await client.delete(f"/api/datasets/{dataset_id}")
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["detail"] == {"forecast_runs": 1, "scored_runs": 0}
    assert await _exists(ForecastRun, run_id)
    assert export.exists() and all(path.exists() for path in files)

    confirmed = await client.delete(f"/api/datasets/{dataset_id}", params={"confirm": "true"})

    assert confirmed.status_code == 204, confirmed.text
    assert not await _exists(Dataset, dataset_id)
    assert not await _exists(ForecastRun, run_id)
    assert not export.exists()
    assert not any(path.exists() for path in files)


async def test_actuals_other_runs_were_scored_against_are_a_dependency(client) -> None:
    forecast_dataset = await _upload(client, "plan")
    actuals_dataset = await _upload(client, "actuals")
    scored = await _run(forecast_dataset, RunStatus.COMPLETED, scored_dataset_id=actuals_dataset)

    refused = await client.delete(f"/api/datasets/{actuals_dataset}")
    assert refused.status_code == 409
    assert refused.json()["error"]["detail"] == {"forecast_runs": 0, "scored_runs": 1}

    confirmed = await client.delete(f"/api/datasets/{actuals_dataset}", params={"confirm": "true"})
    assert confirmed.status_code == 204, confirmed.text
    assert await _exists(ForecastRun, scored)


async def test_a_rolled_back_deletion_leaves_the_files_in_place(client, monkeypatch) -> None:
    dataset_id = await _upload(client, "rollback")
    files = await _files_of(dataset_id)
    run_id = await _run(dataset_id, RunStatus.COMPLETED)
    export = await _export(run_id)

    async def failing_commit(self) -> None:
        raise RuntimeError("the database went away mid-commit")

    from sqlalchemy.ext.asyncio import AsyncSession

    monkeypatch.setattr(AsyncSession, "commit", failing_commit)
    with pytest.raises(RuntimeError):
        async with session_scope() as session:
            await dataset_service.delete_dataset(session, dataset_id, confirm=True)
    monkeypatch.undo()

    assert await _exists(Dataset, dataset_id)
    assert await _exists(ForecastRun, run_id)
    assert export.exists()
    assert all(path.exists() for path in files)


async def test_file_removal_is_retried_and_a_leftover_is_reported(monkeypatch, caplog) -> None:
    attempts: list[str] = []

    async def flaky(path) -> bool:
        attempts.append(str(path))
        return len(attempts) >= 2

    monkeypatch.setattr(dataset_service, "remove_file", flaky)
    monkeypatch.setattr(dataset_service.asyncio, "sleep", _no_wait)

    await dataset_service._remove_with_retry("a.parquet")
    assert attempts == ["a.parquet", "a.parquet"]

    async def stuck(path) -> bool:
        return False

    monkeypatch.setattr(dataset_service, "remove_file", stuck)
    await dataset_service._remove_with_retry("b.parquet")
    assert "b.parquet" in caplog.text


async def _no_wait(_seconds: float) -> None:
    return None
