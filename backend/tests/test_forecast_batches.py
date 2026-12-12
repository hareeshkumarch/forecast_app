from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError as SchemaError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes import batches
from app.database.sample_data import generate_csv_bytes
from app.models.entities import Dataset, ForecastBatch, ForecastRun
from app.models.enums import MeasureAggregation, RunStatus
from app.schemas.forecast import ForecastBatchRequest
from app.services import batch_service, dataset_service, forecast_service


async def _panel(session: AsyncSession) -> Dataset:
    dataset, _profile = await dataset_service.create_from_upload(
        session, generate_csv_bytes(), "panel.csv", name="Panel"
    )
    await session.commit()
    return dataset


def _request(dataset_id: uuid.UUID, **extra: object) -> dict[str, object]:
    return {
        "dataset_id": str(dataset_id),
        "name": "Plan",
        "horizon": 3,
        "max_folds": 1,
        "group_by": ["region"],
        "measures": [
            {"target_column": "revenue", "aggregation": "sum", "unit": "USD"},
            {"target_column": "units_sold", "aggregation": "mean", "unit": "units"},
        ],
        **extra,
    }


def test_a_batch_request_needs_at_least_two_distinct_measures() -> None:
    base = _request(uuid.uuid4())

    with pytest.raises(SchemaError, match="at least 2"):
        ForecastBatchRequest.model_validate({**base, "measures": base["measures"][:1]})  # type: ignore[index]
    with pytest.raises(SchemaError, match="same measure twice"):
        ForecastBatchRequest.model_validate(
            {**base, "measures": [{"target_column": "revenue"}, {"target_column": "revenue"}]}
        )


def test_a_batch_sets_targets_per_measure_and_keeps_them_out_of_the_grouping() -> None:
    base = _request(uuid.uuid4())

    with pytest.raises(SchemaError, match="for each measure"):
        ForecastBatchRequest.model_validate({**base, "target_column": "revenue"})
    with pytest.raises(SchemaError, match="cannot be both a measure"):
        ForecastBatchRequest.model_validate({**base, "group_by": ["units_sold"]})


async def test_a_batch_starts_one_run_per_measure_with_shared_settings(
    client, session: AsyncSession
) -> None:
    dataset = await _panel(session)

    response = await client.post("/api/forecast-batches", json=_request(dataset.id))

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["name"] == "Plan"
    assert [m["target_column"] for m in body["measures"]] == ["revenue", "units_sold"]
    assert [m["unit"] for m in body["measures"]] == ["USD", "units"]
    assert [m["aggregation"] for m in body["measures"]] == ["sum", "mean"]
    assert all(m["attempts"] == 1 for m in body["measures"])
    runs = [m["run"] for m in body["measures"]]
    assert {run["batch_id"] for run in runs} == {body["id"]}
    assert {tuple(run["group_by"]) for run in runs} == {("region",)}
    assert {run["horizon"] for run in runs} == {3}
    assert [run["unit"] for run in runs] == ["USD", "units"]
    assert body["counts"]["all"] == 2


async def test_a_measure_a_run_would_refuse_refuses_the_whole_batch(
    client, session: AsyncSession
) -> None:
    dataset = await _panel(session)
    payload = _request(
        dataset.id,
        group_by=[],
        measures=[{"target_column": "revenue"}, {"target_column": "region"}],
    )

    response = await client.post("/api/forecast-batches", json=payload)

    assert response.status_code == 422
    assert response.json()["error"]["message"].startswith("region: ")
    assert response.json()["error"]["detail"]["measure"] == "region"
    assert await session.scalar(select(ForecastBatch.id)) is None
    assert await session.scalar(select(ForecastRun.id)) is None


async def test_a_partly_failed_batch_retries_only_what_failed(session: AsyncSession) -> None:
    dataset = await _panel(session)
    batch, runs = await batch_service.create_batch(
        session,
        dataset_id=dataset.id,
        name="Plan",
        measures=[{"target_column": "revenue"}, {"target_column": "units_sold"}],
        horizon=3,
    )
    runs[0].status = RunStatus.COMPLETED
    runs[1].status = RunStatus.FAILED
    runs[1].error_message = "Could not fit."
    await session.commit()

    before = await batch_service.get_batch(session, batch.id)
    retried = await batch_service.retry_failed(session, batch.id)
    await session.commit()
    after = await batch_service.get_batch(session, batch.id)

    assert [measure.run.status for measure in before.measures if measure.run] == [
        RunStatus.COMPLETED,
        RunStatus.FAILED,
    ]
    assert [run.target_column for run in retried] == ["units_sold"]
    assert retried[0].retry_of_run_id == runs[1].id
    assert retried[0].batch_id == batch.id
    assert [measure.attempts for measure in after.measures] == [1, 2]
    assert after.measures[1].run is not None
    assert after.measures[1].run.status is RunStatus.PENDING


async def test_the_batch_reports_a_partial_failure(client, session: AsyncSession) -> None:
    dataset = await _panel(session)
    batch, runs = await batch_service.create_batch(
        session,
        dataset_id=dataset.id,
        name="Plan",
        measures=[{"target_column": "revenue"}, {"target_column": "units_sold"}],
        horizon=3,
    )
    runs[0].status = RunStatus.COMPLETED
    runs[1].status = RunStatus.FAILED
    await session.commit()

    body = (await client.get(f"/api/forecast-batches/{batch.id}")).json()

    assert body["state"] == "partial"
    assert body["counts"] == {"all": 2, "completed": 1, "active": 0, "failed": 1}


async def test_a_batch_says_how_far_back_a_waiting_measure_is(
    client, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset = await _panel(session)
    batch, runs = await batch_service.create_batch(
        session,
        dataset_id=dataset.id,
        name="Plan",
        measures=[{"target_column": "revenue"}, {"target_column": "units_sold"}],
        horizon=3,
    )
    await session.commit()
    waiting = runs[1].id
    monkeypatch.setattr(
        batches.scheduler, "position_of", lambda run_id: 2 if run_id == waiting else None
    )

    body = (await client.get(f"/api/forecast-batches/{batch.id}")).json()

    assert [measure["queue_ahead"] for measure in body["measures"]] == [None, 2]


async def test_retrying_a_batch_with_nothing_failed_is_refused(
    client, session: AsyncSession
) -> None:
    dataset = await _panel(session)
    batch, _runs = await batch_service.create_batch(
        session,
        dataset_id=dataset.id,
        name="Plan",
        measures=[{"target_column": "revenue"}, {"target_column": "units_sold"}],
        horizon=3,
    )
    await session.commit()

    response = await client.post(f"/api/forecast-batches/{batch.id}/retry")

    assert response.status_code == 422
    assert "nothing to retry" in response.json()["error"]["message"]


async def test_each_measure_runs_to_completion_on_its_own(session: AsyncSession) -> None:
    dataset = await _panel(session)
    _batch, runs = await batch_service.create_batch(
        session,
        dataset_id=dataset.id,
        name="Plan",
        measures=[
            {"target_column": "revenue", "unit": "USD"},
            {"target_column": "units_sold", "aggregation": "mean"},
        ],
        horizon=3,
        max_folds=1,
    )
    run_ids = [run.id for run in runs]
    await session.commit()

    statuses = [await forecast_service.execute_run(run_id) for run_id in run_ids]
    session.expire_all()
    stored = [await session.get(ForecastRun, run_id) for run_id in run_ids]

    assert statuses == [RunStatus.COMPLETED, RunStatus.COMPLETED]
    assert [run.aggregation for run in stored if run] == [
        MeasureAggregation.SUM,
        MeasureAggregation.MEAN,
    ]
    assert [run.unit for run in stored if run] == ["USD", None]


async def test_batches_are_listed_newest_first_and_by_dataset(
    client, session: AsyncSession
) -> None:
    first = await _panel(session)
    second = await _panel(session)
    for dataset in (first, second):
        await batch_service.create_batch(
            session,
            dataset_id=dataset.id,
            name=f"Plan {dataset.id}",
            measures=[{"target_column": "revenue"}, {"target_column": "units_sold"}],
            horizon=3,
        )
    await session.commit()

    everything = (await client.get("/api/forecast-batches")).json()["rows"]
    mine = (await client.get("/api/forecast-batches", params={"dataset_id": str(first.id)})).json()

    assert [row["dataset_id"] for row in everything] == [str(second.id), str(first.id)]
    assert [row["dataset_id"] for row in mine["rows"]] == [str(first.id)]


async def test_deleting_the_dataset_removes_its_batches(client, session: AsyncSession) -> None:
    dataset = await _panel(session)
    dataset_id = dataset.id
    batch, runs = await batch_service.create_batch(
        session,
        dataset_id=dataset_id,
        name="Plan",
        measures=[{"target_column": "revenue"}, {"target_column": "units_sold"}],
        horizon=3,
    )
    batch_id = batch.id
    for run in runs:
        run.status = RunStatus.FAILED
    await session.commit()

    response = await client.delete(f"/api/datasets/{dataset_id}", params={"confirm": "true"})

    assert response.status_code == 204, response.text
    session.expire_all()
    assert await session.get(ForecastBatch, batch_id) is None
