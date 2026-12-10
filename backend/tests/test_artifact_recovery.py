from __future__ import annotations

import hashlib
import io
import json
import shutil
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from botocore.exceptions import ClientError
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import recovery
from app.core import object_store
from app.core.config import settings
from app.core.errors import ForecastError
from app.database.base import utcnow
from app.database.sample_data import generate_csv_bytes
from app.models.entities import Artifact, DatasetVersion, ExportJob
from app.models.enums import ArtifactKind, ExportFormat, RunStatus
from app.reporting import exporter
from app.services import artifact_service, dataset_service, forecast_service


class FakeBucket:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    @staticmethod
    def _absent(operation: str) -> ClientError:
        return ClientError({"Error": {"Code": "NoSuchKey", "Message": "absent"}}, operation)

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, ContentType: str) -> dict:
        self.objects[Key] = bytes(Body)
        return {}

    def get_object(self, *, Bucket: str, Key: str) -> dict:
        if Key not in self.objects:
            raise self._absent("GetObject")
        return {"Body": io.BytesIO(self.objects[Key])}

    def head_object(self, *, Bucket: str, Key: str) -> dict:
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject")
        return {}

    def delete_object(self, *, Bucket: str, Key: str) -> dict:
        self.objects.pop(Key, None)
        return {}

    @property
    def copies(self) -> list[str]:
        return sorted(key for key in self.objects if key.startswith(f"{artifact_service.PREFIX}/"))


@pytest.fixture
def bucket(monkeypatch: pytest.MonkeyPatch) -> FakeBucket:
    fake = FakeBucket()
    monkeypatch.setattr(settings, "storage_bucket", "forecast-artifacts")
    monkeypatch.setattr(settings, "storage_endpoint", "https://storage.example/s3")
    monkeypatch.setattr(settings, "storage_access_key_id", "key-id")
    monkeypatch.setattr(settings, "storage_secret_access_key", "secret")
    monkeypatch.setattr(object_store, "_build_client", lambda: fake)
    object_store.reset_client()
    yield fake
    object_store.reset_client()


async def _dataset(session: AsyncSession) -> uuid.UUID:
    dataset, _profile = await dataset_service.create_from_upload(
        session, generate_csv_bytes(), "sales.csv", name="Recovered sales"
    )
    await session.commit()
    return dataset.id


async def _completed_run(session: AsyncSession, dataset_id: uuid.UUID) -> uuid.UUID:
    run = await forecast_service.create_run(
        session,
        dataset_id=dataset_id,
        name="issued before the outage",
        horizon=3,
        max_folds=1,
        candidate_models=["seasonal_naive", "ets", "gradient_boosting"],
    )
    run_id = run.id
    await session.commit()
    assert await forecast_service.execute_run(run_id) is RunStatus.COMPLETED
    session.expire_all()
    return run_id


def _lose_the_disk() -> None:
    for directory in (settings.uploads_dir, settings.parquet_dir, settings.exports_dir):
        shutil.rmtree(directory, ignore_errors=True)
    settings.ensure_directories()


async def test_a_new_version_is_recorded_under_its_digest(session: AsyncSession) -> None:
    dataset_id = await _dataset(session)

    version = await session.scalar(
        select(DatasetVersion).where(DatasetVersion.dataset_id == dataset_id)
    )
    artifact = await session.scalar(select(Artifact))

    assert version is not None and artifact is not None
    assert artifact.digest == version.content_sha256
    assert artifact.kind is ArtifactKind.DATASET_VERSION
    assert artifact.object_key == f"artifacts/{artifact.digest[:2]}/{artifact.digest}.parquet"
    assert artifact.stored_at is None, "nothing is copied until the keeper runs"
    assert artifact.size_bytes == Path(version.parquet_path).stat().st_size


async def test_without_a_bucket_the_report_says_nothing_is_recoverable(
    session: AsyncSession,
) -> None:
    await _dataset(session)

    report = await artifact_service.check(session)

    assert report.bucket_configured is False
    assert report.recoverable is False
    assert report.referenced == 1 and report.in_bucket == 0
    assert len(report.pending) == 1


async def test_a_lost_instance_is_restored_and_its_forecast_reproduced(
    session: AsyncSession, client: AsyncClient, bucket: FakeBucket
) -> None:
    dataset_id = await _dataset(session)
    run_id = await _completed_run(session, dataset_id)

    issued = await client.get(f"/api/exports/{run_id}", params={"format": "csv"})
    assert issued.status_code == 200, issued.text
    export_id = issued.headers["x-export-id"]
    assert issued.headers["x-content-sha256"] == hashlib.sha256(issued.content).hexdigest()

    await artifact_service.maintain()
    session.expire_all()
    before = await artifact_service.check(session)
    assert before.recoverable, before.as_dict()
    assert before.in_bucket == before.referenced == 2
    assert bucket.copies == sorted(
        artifact.object_key for artifact in (await session.scalars(select(Artifact))).all()
    )

    _lose_the_disk()

    lost = await artifact_service.check(session)
    assert len(lost.missing_locally) == 2
    assert lost.unrecoverable == []

    again = await client.get(f"/api/exports/files/{export_id}")
    assert again.status_code == 200, again.text
    assert again.content == issued.content, "the issued export comes back byte for byte"

    reproduced = await forecast_service.reproduce(session, run_id)
    assert reproduced.matched, reproduced
    assert reproduced.periods == 3

    restored = await artifact_service.restore_all(session)
    assert restored.failed == []

    reissued = await client.get(f"/api/exports/{run_id}", params={"format": "csv"})
    assert reissued.status_code == 200
    assert reissued.content == issued.content


async def test_restoring_never_overwrites_a_file_that_changed(
    session: AsyncSession, bucket: FakeBucket
) -> None:
    dataset_id = await _dataset(session)
    run_id = await _completed_run(session, dataset_id)
    await artifact_service.maintain()

    version = await session.scalar(
        select(DatasetVersion).where(DatasetVersion.dataset_id == dataset_id)
    )
    assert version is not None
    path = Path(version.parquet_path)
    path.write_bytes(b"not the version that was pinned")

    assert await artifact_service.restore(path, version.content_sha256) is False
    assert path.read_bytes() == b"not the version that was pinned"
    with pytest.raises(ForecastError, match="no longer matches"):
        await forecast_service.reproduce(session, run_id)


async def test_a_released_copy_outlives_the_database_backups(
    session: AsyncSession, bucket: FakeBucket
) -> None:
    dataset_id = await _dataset(session)
    await artifact_service.maintain()
    assert len(bucket.copies) == 1

    await dataset_service.delete_dataset(session, dataset_id, confirm=True)
    swept = await artifact_service.sweep(session)
    await session.commit()
    assert swept.released == 1 and swept.deleted == []
    assert len(bucket.copies) == 1, "a database restored from last week's backup still needs it"

    grace = timedelta(days=settings.artifact_release_grace_days)
    early = await artifact_service.sweep(session, utcnow() + grace - timedelta(hours=1))
    assert early.deleted == [] and len(bucket.copies) == 1

    late = await artifact_service.sweep(session, utcnow() + grace + timedelta(hours=1))
    await session.commit()
    assert len(late.deleted) == 1
    assert bucket.copies == []
    assert await session.scalar(select(Artifact)) is None


async def test_a_copy_referenced_again_is_reclaimed(
    session: AsyncSession, bucket: FakeBucket
) -> None:
    first = await _dataset(session)
    await artifact_service.maintain()
    await dataset_service.delete_dataset(session, first, confirm=True)
    await artifact_service.sweep(session)
    await session.commit()

    await _dataset(session)
    swept = await artifact_service.sweep(session)

    artifact = await session.scalar(select(Artifact))
    assert artifact is not None and artifact.released_at is None
    assert swept.released == 0
    assert len(bucket.copies) == 1


async def test_files_made_before_the_ledger_are_picked_up(
    session: AsyncSession, bucket: FakeBucket
) -> None:
    await _dataset(session)
    await session.execute(Artifact.__table__.delete())
    await session.commit()
    assert len((await artifact_service.check(session)).untracked) == 1

    await artifact_service.maintain()

    report = await artifact_service.check(session)
    assert report.untracked == [] and report.recoverable


async def test_an_unknown_export_id_is_not_found(client: AsyncClient) -> None:
    response = await client.get(f"/api/exports/files/{uuid.uuid4()}")

    assert response.status_code == 404


async def test_an_export_records_its_digest(session: AsyncSession) -> None:
    dataset_id = await _dataset(session)
    run_id = await _completed_run(session, dataset_id)

    job = await exporter.create_export(session, run_id, ExportFormat.CSV)

    stored = await session.get(ExportJob, job.id)
    assert stored is not None and stored.content_sha256 is not None
    assert (
        stored.content_sha256
        == hashlib.sha256(Path(stored.file_path or "").read_bytes()).hexdigest()
    )
    kinds = {artifact.kind for artifact in (await session.scalars(select(Artifact))).all()}
    assert kinds == {ArtifactKind.DATASET_VERSION, ArtifactKind.EXPORT}


async def test_the_recovery_command_runs_the_drill(
    session: AsyncSession, bucket: FakeBucket, capsys: pytest.CaptureFixture[str]
) -> None:
    dataset_id = await _dataset(session)
    run_id = await _completed_run(session, dataset_id)

    assert await recovery.check() == 1, "nothing is in the bucket yet"
    assert await recovery.push() == 0
    assert await recovery.check() == 0
    capsys.readouterr()

    _lose_the_disk()

    assert await recovery.restore() == 0
    assert json.loads(capsys.readouterr().out)["failed"] == []
    assert await recovery.reproduce(run_id) == 0
    assert json.loads(capsys.readouterr().out)["matched"] is True


async def test_the_recovery_command_explains_a_run_it_cannot_reproduce(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert await recovery.run(recovery.parse(["reproduce", str(uuid.uuid4())])) == 1
    assert "error" in json.loads(capsys.readouterr().out)
