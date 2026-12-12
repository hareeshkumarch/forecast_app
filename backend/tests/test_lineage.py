from __future__ import annotations

import hashlib
import uuid
from pathlib import Path

import polars as pl
import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ForecastError, ValidationError
from app.database import seed
from app.database.sample_data import generate_rows
from app.models.entities import ActualsFeed, Connector, Dataset, ForecastRun
from app.models.enums import ActualsCheck, ForecastFrequency, RunStatus
from app.services import dataset_service, forecast_service, lineage_service, scoring_service
from app.services.run_queries import resolve_run
from tests.test_scoring import (
    HORIZON,
    WITHHELD,
    _csv,
    _dataset,
    _months,
    _pdf_text,
    _rows_through,
    _run_on,
    _scaled,
)

CONTRADICTION_FACTOR = 3.0


async def _versions(session: AsyncSession, dataset_id: uuid.UUID) -> list[int]:
    return [version.number for version in await lineage_service.versions_of(session, dataset_id)]


async def _partial_and_full(session: AsyncSession) -> tuple[uuid.UUID, uuid.UUID]:
    cutoff = _months()[-(WITHHELD + 1)]
    partial = await _dataset(session, _rows_through(cutoff), "Through the cutoff")
    full = await _dataset(session, generate_rows(), "The whole panel")
    return partial, full


async def _configure(
    session: AsyncSession, dataset_id: uuid.UUID, target: str, name: str | None = None
) -> None:
    await dataset_service.configure(
        session,
        dataset_id,
        time_column="order_date",
        target_column=target,
        frequency=ForecastFrequency.MONTHLY,
        horizon=HORIZON,
        name=name,
    )
    await session.commit()


async def test_real_uploads_named_like_the_demo_are_never_seeded(session: AsyncSession) -> None:
    first = await _dataset(session, generate_rows(), seed.SAMPLE_DATASET_NAME)
    second = await _dataset(session, _scaled(2), seed.SAMPLE_DATASET_NAME)
    assert first != second
    assert await seed.seed()
    assert await session.scalar(select(Connector.id)) is None
    assert await session.scalar(select(ForecastRun.id)) is None
    uploads = (await session.scalars(select(Dataset))).all()
    assert len({item.parquet_path for item in uploads}) == 2
    assert {item.source_kind for item in uploads} == {"upload"}


async def test_demo_data_is_isolated_from_real_forecasts(session: AsyncSession) -> None:
    sample = await seed.seed_dataset()
    assert sample is not None and sample.source_kind == "sample"
    again = await seed.seed_dataset()
    assert again is not None and again.id == sample.id
    demo_run = await _run_on(session, sample.id)
    latest = await resolve_run(session, None)
    assert latest is not None and latest.id == demo_run

    cutoff = _months()[-(WITHHELD + 1)]
    real = await _dataset(session, _rows_through(cutoff), seed.SAMPLE_DATASET_NAME)
    assert await resolve_run(session, None) is None
    run_id = await _run_on(session, real)
    card = await scoring_service.score_run(session, run_id)
    assert card.source_dataset_id is None
    with pytest.raises(ValidationError, match="Demo data"):
        await scoring_service.score_run(session, run_id, dataset_id=sample.id)


async def test_a_version_must_exist_and_belong_to_its_run(session: AsyncSession) -> None:
    partial, full = await _partial_and_full(session)
    version = (await lineage_service.versions_of(session, full))[0]
    run = ForecastRun(dataset_id=partial)
    assert await lineage_service.pinned_input(session, run) is None
    for version_id in (uuid.uuid4(), version.id):
        run.dataset_version_id = version_id
        with pytest.raises(ForecastError, match="pinned version"):
            await lineage_service.pinned_input(session, run)


async def test_an_upload_is_version_one_named_by_the_hash_of_its_stored_file(
    session: AsyncSession,
) -> None:
    dataset_id = await _dataset(session, generate_rows(), "Panel")
    dataset = await session.get(Dataset, dataset_id)
    assert dataset is not None

    stored = hashlib.sha256(Path(dataset.parquet_path or "").read_bytes()).hexdigest()
    (version,) = await lineage_service.versions_of(session, dataset_id)

    assert version.number == 1
    assert version.content_sha256 == stored == dataset.content_sha256
    assert version.config["target_column"] == dataset.target_column
    assert version.row_count == dataset.row_count


async def test_a_new_setting_adds_a_version_and_a_repeated_one_does_not(
    session: AsyncSession,
) -> None:
    dataset_id = await _dataset(session, generate_rows(), "Panel")
    await _configure(session, dataset_id, "revenue")
    settled = await _versions(session, dataset_id)

    await _configure(session, dataset_id, "revenue", name="Renamed panel")
    assert (
        await _versions(session, dataset_id) == settled
    ), "the same settings under a new name are the same version"

    await _configure(session, dataset_id, "units_sold")
    assert await _versions(session, dataset_id) == [settled[0] + 1, *settled]

    versions = await lineage_service.versions_of(session, dataset_id)
    assert len({version.content_sha256 for version in versions}) == 1
    assert len({version.config_sha256 for version in versions}) == len(versions)
    assert versions[0].config["target_column"] == "units_sold"


async def test_a_run_keeps_the_version_it_was_started_on(session: AsyncSession) -> None:
    dataset_id = await _dataset(session, generate_rows(), "Panel")
    await _configure(session, dataset_id, "revenue")

    first = await forecast_service.create_run(session, dataset_id=dataset_id, horizon=HORIZON)
    first_id, pinned = first.id, first.dataset_version_id
    await session.commit()

    await _configure(session, dataset_id, "units_sold")
    second = await forecast_service.create_run(session, dataset_id=dataset_id, horizon=HORIZON)
    repinned = second.dataset_version_id
    await session.commit()

    assert pinned is not None and repinned is not None
    assert repinned != pinned
    session.expire_all()
    assert (await forecast_service.get_run(session, first_id)).dataset_version_id == pinned


async def test_a_run_refuses_data_that_no_longer_matches_its_version(
    session: AsyncSession,
) -> None:
    dataset_id = await _dataset(session, generate_rows(), "Panel")
    run = await forecast_service.create_run(
        session, dataset_id=dataset_id, horizon=HORIZON, max_folds=1
    )
    run_id = run.id
    await session.commit()

    dataset = await session.get(Dataset, dataset_id)
    assert dataset is not None
    stored = Path(dataset.parquet_path or "")
    pl.read_parquet(stored).head(-1).write_parquet(stored)

    assert await forecast_service.execute_run(run_id) is RunStatus.FAILED
    session.expire_all()
    failed = await forecast_service.get_run(session, run_id)
    assert "no longer matches version 1" in (failed.error_message or "")


async def test_scoring_names_the_feed_the_source_version_and_the_check(
    session: AsyncSession,
) -> None:
    partial, full = await _partial_and_full(session)
    run_id = await _run_on(session, partial)

    card = await scoring_service.score_run(session, run_id)
    await session.commit()

    assert card.source_dataset_id == full
    lineage = card.lineage
    assert lineage is not None
    assert lineage.trained_on is not None and lineage.trained_on.version.dataset_id == partial
    assert lineage.scored_against is not None
    assert lineage.scored_against.version.dataset_id == full
    assert lineage.scored_against.dataset_name == "The whole panel"
    assert lineage.check is ActualsCheck.AGREES

    assert lineage.actuals is not None
    assert lineage.actuals.feed.target_column == "revenue"
    assert lineage.actuals.periods == HORIZON
    assert lineage.actuals.sources == 1
    assert lineage.actuals.revised == 0

    session.expire_all()
    stored = await scoring_service.stored_scorecard(session, run_id)
    assert stored.lineage is not None and stored.lineage.check is ActualsCheck.AGREES


async def test_a_hand_picked_source_that_contradicts_the_history_is_flagged(
    session: AsyncSession,
) -> None:
    partial, _ = await _partial_and_full(session)
    contradicting = await _dataset(session, _scaled(CONTRADICTION_FACTOR), "Someone else's panel")
    run_id = await _run_on(session, partial)

    card = await scoring_service.score_run(session, run_id, dataset_id=contradicting)
    await session.commit()

    assert card.lineage is not None
    assert card.lineage.check is ActualsCheck.DIFFERS


async def test_two_measures_from_one_dataset_keep_their_own_feeds(
    session: AsyncSession,
) -> None:
    partial, full = await _partial_and_full(session)
    revenue = await _run_on(session, partial)
    units_run = await forecast_service.create_run(
        session, dataset_id=partial, target_column="units_sold", horizon=HORIZON, max_folds=1
    )
    units = units_run.id
    await session.commit()
    assert await forecast_service.execute_run(units) is RunStatus.COMPLETED
    session.expire_all()

    for run_id in (revenue, units):
        await scoring_service.score_run(session, run_id, dataset_id=full)
        await session.commit()

    feeds = list(
        await session.scalars(select(ActualsFeed).where(ActualsFeed.dataset_id == partial))
    )
    assert sorted(feed.target_column for feed in feeds) == ["revenue", "units_sold"]

    session.expire_all()
    card = await scoring_service.stored_scorecard(session, revenue)
    assert card.restated_since_scoring == 0, "another measure's readings are not restatements"


async def test_lineage_is_served_and_exported(client: AsyncClient) -> None:
    cutoff = _months()[-(WITHHELD + 1)]

    async def upload(rows: list[dict[str, object]], name: str) -> str:
        response = await client.post(
            "/api/datasets/upload",
            files={"file": (f"{name}.csv", _csv(rows), "text/csv")},
            data={"name": name},
        )
        assert response.status_code == 201, response.text
        return str(response.json()["dataset"]["id"])

    partial = await upload(_rows_through(cutoff), "Through the cutoff")
    await upload(generate_rows(), "The whole panel")

    versions = (await client.get(f"/api/datasets/{partial}/versions")).json()
    assert [version["number"] for version in versions] == [1]

    started = await client.post(
        "/api/forecasts/run", json={"dataset_id": partial, "horizon": HORIZON, "max_folds": 1}
    )
    run_id = started.json()["id"]
    async with client.stream("GET", f"/api/forecasts/{run_id}/events") as stream:
        async for _ in stream.aiter_lines():
            pass

    card = (await client.post(f"/api/forecasts/{run_id}/score", json={})).json()
    lineage = card["lineage"]
    assert lineage["trained_on"]["id"] == versions[0]["id"]
    assert lineage["trained_on"]["reference"].startswith("Through the cutoff v1 · ")
    assert lineage["scored_against"]["dataset_name"] == "The whole panel"
    assert lineage["check"] == "agrees"
    assert lineage["actuals"]["periods"] == HORIZON

    feeds = (await client.get(f"/api/datasets/{partial}/actuals-feeds")).json()
    assert [feed["id"] for feed in feeds] == [lineage["actuals"]["id"]]
    assert feeds[0]["name"] == "revenue actuals (monthly, sum)"

    exported = (await client.get(f"/api/exports/{run_id}?format=csv")).text
    header, *lines = exported.strip().splitlines()
    assert header.endswith(",input_version,actual_source")
    assert all(lineage["trained_on"]["reference"] in line for line in lines)
    assert any(line.endswith(lineage["scored_against"]["reference"]) for line in lines)

    pdf = (await client.get(f"/api/exports/{run_id}?format=pdf")).content
    rendered = _pdf_text(pdf)
    assert "WHERE THE NUMBERS CAME FROM" in rendered
    assert "revenue actuals" in rendered

    missing = await client.get(f"/api/datasets/{uuid.uuid4()}/versions")
    assert missing.status_code == 404
