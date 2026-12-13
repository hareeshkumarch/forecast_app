from __future__ import annotations

from httpx import AsyncClient

from app.forecasting.drivers import MAX_DRIVERS
from app.forecasting.engine import LEAF_MODELS
from app.forecasting.frequency import HORIZON_LIMITS
from app.models.enums import ForecastFrequency, ModelKind


async def _capabilities(client: AsyncClient) -> dict:
    response = await client.get("/api/health/capabilities")
    assert response.status_code == 200, response.text
    return dict(response.json())


async def test_the_app_is_told_how_many_drivers_a_model_keeps(client: AsyncClient) -> None:
    body = await _capabilities(client)

    assert body["max_drivers_used"] == MAX_DRIVERS
    assert body["max_drivers_used"] <= body["max_covariates"]


async def test_the_app_is_told_which_models_are_tried_per_series(client: AsyncClient) -> None:
    body = await _capabilities(client)

    assert body["per_series_models"] == [kind.value for kind in LEAF_MODELS]
    assert set(body["per_series_models"]) < {kind.value for kind in ModelKind}
    assert "sarimax" not in body["per_series_models"]


async def test_the_app_is_told_the_horizon_limit_of_every_frequency(client: AsyncClient) -> None:
    body = await _capabilities(client)

    assert body["horizon_limits"] == {
        frequency.value: limit for frequency, limit in HORIZON_LIMITS.items()
    }
    assert set(body["horizon_limits"]) == {frequency.value for frequency in ForecastFrequency}
    assert body["horizon_limits"]["hourly"] == 720
    assert body["horizon_limits"]["daily"] == 365
