from __future__ import annotations

import uuid
from datetime import date, timedelta

import pytest
from httpx import AsyncClient
from pydantic import ValidationError as SchemaError

from app.core.errors import ValidationError
from app.forecasting.frequency import HORIZON_LIMITS, LONGEST_HORIZON, horizon_limit
from app.models.entities import Dataset
from app.models.enums import ForecastFrequency
from app.schemas.dataset import DatasetConfigureRequest
from app.schemas.forecast import ForecastRunRequest
from app.services.run_requests import _validated_horizon

HOURLY = ForecastFrequency.HOURLY
DAILY = ForecastFrequency.DAILY
UNCHANGED = [frequency for frequency in ForecastFrequency if frequency is not HOURLY]


def _history(days: int) -> Dataset:
    start = date(2020, 1, 1)
    return Dataset(date_range_start=start, date_range_end=start + timedelta(days=days - 1))


def _daily_rows(days: int = 60) -> bytes:
    lines = ["day,revenue"]
    lines += [f"{date(2024, 1, 1) + timedelta(days=i):%Y-%m-%d},{100 + i}" for i in range(days)]
    return ("\n".join(lines) + "\n").encode()


async def _daily_dataset(client: AsyncClient) -> dict:
    upload = await client.post(
        "/api/datasets/upload", files={"file": ("daily.csv", _daily_rows(), "text/csv")}
    )
    assert upload.status_code == 201, upload.text
    dataset = dict(upload.json()["dataset"])
    assert dataset["frequency"] == "daily"
    return dataset


def test_hourly_data_can_look_720_periods_ahead_and_no_other_limit_moved() -> None:
    assert horizon_limit(HOURLY) == 720
    assert {horizon_limit(frequency) for frequency in UNCHANGED} == {365}
    assert set(HORIZON_LIMITS) == set(ForecastFrequency)
    assert LONGEST_HORIZON == 720


def test_720_periods_are_accepted_for_hourly_data() -> None:
    assert _validated_horizon(720, _history(90), HOURLY, requested=True) == 720


def test_721_periods_are_refused_for_hourly_data_naming_the_limit_and_the_frequency() -> None:
    with pytest.raises(ValidationError) as refused:
        _validated_horizon(721, _history(90), HOURLY, requested=True)

    assert "720" in refused.value.message
    assert "hourly" in refused.value.message
    assert refused.value.detail == {"frequency": "hourly", "horizon_limit": 720}


def test_366_periods_are_refused_for_daily_data_naming_the_limit_and_the_frequency() -> None:
    with pytest.raises(ValidationError) as refused:
        _validated_horizon(366, _history(4 * 365), DAILY, requested=True)

    assert "365" in refused.value.message
    assert "daily" in refused.value.message
    assert refused.value.detail == {"frequency": "daily", "horizon_limit": 365}


@pytest.mark.parametrize("frequency", UNCHANGED)
def test_every_other_frequency_keeps_its_365_period_limit(frequency: ForecastFrequency) -> None:
    assert _validated_horizon(365, Dataset(), frequency, requested=True) == 365

    with pytest.raises(ValidationError) as refused:
        _validated_horizon(366, Dataset(), frequency, requested=True)

    assert frequency.value in refused.value.message


def test_a_saved_horizon_past_the_limit_is_shortened_rather_than_refused() -> None:
    assert _validated_horizon(720, Dataset(), DAILY, requested=False) == 365


def test_a_short_history_still_caps_the_horizon_below_the_limit() -> None:
    with pytest.raises(ValidationError) as refused:
        _validated_horizon(400, _history(20), HOURLY, requested=True)

    assert refused.value.detail == {"periods_available": 480, "max_horizon": 240}


def test_a_run_request_takes_up_to_the_longest_limit_before_its_frequency_is_known() -> None:
    assert ForecastRunRequest(dataset_id=uuid.uuid4(), horizon=720).horizon == 720

    with pytest.raises(SchemaError):
        ForecastRunRequest(dataset_id=uuid.uuid4(), horizon=721)


def test_a_dataset_saves_720_periods_for_hourly_data_and_not_for_daily() -> None:
    columns = {"time_column": "when", "target_column": "load"}

    assert DatasetConfigureRequest(**columns, frequency=HOURLY, horizon=720).horizon == 720
    assert DatasetConfigureRequest(**columns, frequency=DAILY, horizon=365).horizon == 365

    with pytest.raises(SchemaError) as refused:
        DatasetConfigureRequest(**columns, frequency=DAILY, horizon=366)

    assert "at most 365 periods" in str(refused.value)
    assert "daily" in str(refused.value)

    with pytest.raises(SchemaError):
        DatasetConfigureRequest(**columns, frequency=HOURLY, horizon=721)


async def test_a_run_asking_for_366_daily_periods_is_told_the_limit(client: AsyncClient) -> None:
    dataset = await _daily_dataset(client)

    response = await client.post(
        "/api/forecasts/run", json={"dataset_id": dataset["id"], "horizon": 366}
    )

    assert response.status_code == 422, response.text
    error = response.json()["error"]
    assert "365" in error["message"]
    assert "daily" in error["message"]
    assert error["detail"] == {"frequency": "daily", "horizon_limit": 365}


async def test_saving_a_horizon_checks_it_against_the_frequency(client: AsyncClient) -> None:
    dataset = await _daily_dataset(client)
    columns = {"time_column": "day", "target_column": "revenue"}

    refused = await client.patch(
        f"/api/datasets/{dataset['id']}", json={**columns, "frequency": "daily", "horizon": 366}
    )
    assert refused.status_code == 422, refused.text
    problems = " ".join(row["msg"] for row in refused.json()["error"]["detail"]["errors"])
    assert "365" in problems
    assert "daily" in problems

    saved = await client.patch(
        f"/api/datasets/{dataset['id']}", json={**columns, "frequency": "hourly", "horizon": 720}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["horizon"] == 720
