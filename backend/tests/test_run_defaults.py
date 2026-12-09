from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.database.sample_data import generate_csv_bytes
from app.models.entities import Dataset
from app.models.enums import MeasureAggregation
from app.services import dataset_service, forecast_service

MAPPING = {
    "date_col": "order_date",
    "target_col": "revenue",
    "series_keys": ["product_category", "region"],
    "covariates": ["units_sold"],
    "frequency": "monthly",
    "aggregation": "mean",
}


async def _upload(session: AsyncSession) -> Dataset:
    dataset, _profile = await dataset_service.create_from_upload(
        session, generate_csv_bytes(), "panel.csv", name="Panel"
    )
    await session.commit()
    return dataset


async def _accept(client, dataset: Dataset) -> dict:
    response = await client.post(f"/api/datasets/{dataset.id}/mapping", json=MAPPING)
    assert response.status_code == 200, response.text
    return response.json()


async def test_a_new_upload_has_no_saved_run_defaults(client, session: AsyncSession) -> None:
    dataset = await _upload(session)

    response = await client.get(f"/api/datasets/{dataset.id}")

    assert response.json()["run_defaults"] is None


async def test_an_accepted_mapping_becomes_the_dataset_run_defaults(
    client, session: AsyncSession
) -> None:
    dataset = await _upload(session)
    await _accept(client, dataset)

    response = await client.get(f"/api/datasets/{dataset.id}")

    assert response.json()["run_defaults"] == {
        "target": "revenue",
        "group_by": ["product_category", "region"],
        "drivers": ["units_sold"],
        "aggregation": "mean",
    }


async def test_the_accepted_mapping_is_remembered_for_the_next_look(
    client, session: AsyncSession
) -> None:
    dataset = await _upload(session)
    await _accept(client, dataset)

    proposal = (await client.get(f"/api/datasets/{dataset.id}/mapping")).json()

    assert proposal["source"] == "remembered"
    assert proposal["needs_confirmation"] is False
    assert proposal["series_keys"] == ["product_category", "region"]
    assert proposal["aggregation"] == "mean"


async def test_a_file_with_the_same_columns_arrives_with_the_saved_defaults(
    client, session: AsyncSession
) -> None:
    first = await _upload(session)
    await _accept(client, first)

    second = await _upload(session)

    assert second.run_defaults == {
        "target": "revenue",
        "group_by": ["product_category", "region"],
        "drivers": ["units_sold"],
        "aggregation": "mean",
    }


async def test_a_run_takes_the_saved_aggregation_unless_it_asks_for_another(
    client, session: AsyncSession
) -> None:
    dataset = await _upload(session)
    dataset_id = dataset.id
    await _accept(client, dataset)
    session.expire_all()

    defaulted = await forecast_service.create_run(session, dataset_id=dataset_id, horizon=3)
    overridden = await forecast_service.create_run(
        session, dataset_id=dataset_id, horizon=3, aggregation=MeasureAggregation.SUM
    )

    assert defaulted.aggregation is MeasureAggregation.MEAN
    assert overridden.aggregation is MeasureAggregation.SUM


async def test_the_saved_aggregation_belongs_to_the_measure_it_was_chosen_for(
    client, session: AsyncSession
) -> None:
    dataset = await _upload(session)
    dataset_id = dataset.id
    await _accept(client, dataset)
    session.expire_all()

    run = await forecast_service.create_run(
        session, dataset_id=dataset_id, horizon=3, target_column="units_sold"
    )

    assert run.aggregation is not MeasureAggregation.MEAN


def test_run_defaults_read_a_remembered_mapping() -> None:
    defaults = dataset_service.run_defaults_from(
        {
            "target_col": "revenue",
            "series_keys": ("region",),
            "covariates": [],
            "aggregation": MeasureAggregation.LAST,
        }
    )

    assert defaults == {
        "target": "revenue",
        "group_by": ["region"],
        "drivers": [],
        "aggregation": "last",
    }
