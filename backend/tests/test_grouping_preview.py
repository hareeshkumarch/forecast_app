from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.budget import Admission
from app.database.sample_data import generate_csv_bytes
from app.datasets import queries
from app.models.entities import Dataset
from app.models.enums import ForecastFrequency
from app.services import dataset_service
from app.services.forecast_service import GroupingPreview


async def _panel(session: AsyncSession) -> Dataset:
    dataset, _profile = await dataset_service.create_from_upload(
        session, generate_csv_bytes(), "panel.csv", name="Panel"
    )
    await session.commit()
    return dataset


def _quality_params(**extra: object) -> dict[str, object]:
    return {
        "time_column": "order_date",
        "target_column": "revenue",
        "frequency": "monthly",
        **extra,
    }


@pytest.mark.parametrize(
    ("requested", "expected"),
    [(None, 500), (0, 500), (7, 7), (1, 1), (10_000, 500)],
)
def test_the_series_limit_falls_back_to_and_is_capped_at_the_default(
    requested: int | None, expected: int
) -> None:
    assert queries.series_limit(requested) == expected


def test_a_preview_past_the_limit_keeps_the_largest_and_pools_the_rest() -> None:
    preview = GroupingPreview(
        columns=["store"],
        series_count=600,
        series_limit=500,
        admission=Admission.QUEUE,
        message="",
    )

    assert preview.own_models == 499
    assert preview.pooled_series == 101


def test_a_preview_within_the_limit_pools_nothing() -> None:
    preview = GroupingPreview(
        columns=["store"],
        series_count=500,
        series_limit=500,
        admission=Admission.INLINE,
        message="",
    )

    assert preview.own_models == 500
    assert preview.pooled_series == 0


async def test_the_quality_preview_counts_the_series_a_grouped_run_makes(
    client, session: AsyncSession
) -> None:
    dataset = await _panel(session)

    response = await client.get(
        f"/api/datasets/{dataset.id}/quality",
        params=_quality_params(group_by=["region", "product_category"], max_series=10),
    )

    assert response.status_code == 200, response.text
    grouping = response.json()["grouping"]
    assert grouping["columns"] == ["region", "product_category"]
    assert grouping["series_count"] == 25
    assert grouping["series_limit"] == 10
    assert grouping["own_models"] == 9
    assert grouping["pooled_series"] == 16
    assert grouping["admission"] == "inline"
    assert grouping["message"]


async def test_the_preview_keeps_the_levels_in_the_order_chosen(
    client, session: AsyncSession
) -> None:
    dataset = await _panel(session)

    response = await client.get(
        f"/api/datasets/{dataset.id}/quality",
        params=_quality_params(group_by=["product_category", "region"]),
    )

    grouping = response.json()["grouping"]
    assert grouping["columns"] == ["product_category", "region"]
    assert grouping["series_limit"] == queries.DEFAULT_MAX_SERIES
    assert grouping["pooled_series"] == 0
    assert grouping["own_models"] == 25


async def test_an_ungrouped_preview_has_no_grouping(client, session: AsyncSession) -> None:
    dataset = await _panel(session)

    response = await client.get(f"/api/datasets/{dataset.id}/quality", params=_quality_params())

    assert response.status_code == 200, response.text
    assert response.json()["grouping"] is None


async def test_the_preview_assesses_the_measure_chosen_for_the_run(
    client, session: AsyncSession
) -> None:
    dataset = await _panel(session)

    revenue = await client.get(f"/api/datasets/{dataset.id}/quality", params=_quality_params())
    units = await client.get(
        f"/api/datasets/{dataset.id}/quality",
        params=_quality_params(target_column="units_sold", group_by=["region"]),
    )

    assert units.status_code == 200, units.text
    assert units.json()["target_column"] == "units_sold"
    assert units.json()["grouping"]["series_count"] == 5
    assert revenue.json()["target_column"] == "revenue"


@pytest.mark.parametrize(
    ("group_by", "fragment"),
    [
        (["warehouse"], "not a column"),
        (["region", "region"], "same column twice"),
        (["revenue"], "time or target column"),
    ],
)
async def test_a_grouping_a_run_would_refuse_is_refused_in_the_preview(
    client, session: AsyncSession, group_by: list[str], fragment: str
) -> None:
    dataset = await _panel(session)

    response = await client.get(
        f"/api/datasets/{dataset.id}/quality", params=_quality_params(group_by=group_by)
    )

    assert response.status_code == 422
    assert fragment in response.text


async def test_the_preview_takes_no_more_levels_than_a_run(client, session: AsyncSession) -> None:
    dataset = await _panel(session)

    response = await client.get(
        f"/api/datasets/{dataset.id}/quality",
        params=_quality_params(group_by=["region", "product_category", "a", "b", "c"]),
    )

    assert response.status_code == 422


async def test_the_preview_pools_exactly_what_the_grouped_aggregation_pools(
    client, session: AsyncSession
) -> None:
    dataset = await _panel(session)

    response = await client.get(
        f"/api/datasets/{dataset.id}/quality",
        params=_quality_params(group_by=["region", "product_category"], max_series=10),
    )
    grouping = response.json()["grouping"]

    series = queries.aggregate_grouped(
        Path(dataset.parquet_path or ""),
        "order_date",
        "revenue",
        ["region", "product_category"],
        ForecastFrequency.MONTHLY,
        max_series=10,
    )
    pooled = [item for item in series if item.pooled_from]

    assert len(series) - len(pooled) == grouping["own_models"]
    assert [item.pooled_from for item in pooled] == [grouping["pooled_series"]]
