from __future__ import annotations

import uuid
from datetime import date

import pytest
from pydantic import ValidationError

from app.core.config import MAX_BACKTEST_FOLDS, Settings, settings
from app.forecasting.backtest import plan_backtest
from app.models.enums import ForecastFrequency
from app.schema.fanout import FanOutConfig
from app.schemas.forecast import ForecastRunRequest

MONTHLY = ForecastFrequency.MONTHLY


@pytest.mark.parametrize("folds", [10, 11, 12])
def test_a_supported_fold_count_is_accepted_and_planned_in_full(folds, monkeypatch) -> None:
    request = ForecastRunRequest(dataset_id=uuid.uuid4(), max_folds=folds)

    assert request.max_folds == folds
    assert Settings(forecast_max_folds=folds).forecast_max_folds == folds
    assert FanOutConfig(frequency=MONTHLY, horizon=3, max_folds=folds).max_folds == folds
    assert plan_backtest(400, 3, MONTHLY, max_folds=folds).n_folds == folds

    monkeypatch.setattr(settings, "forecast_max_folds", folds)
    assert plan_backtest(400, 3, MONTHLY).n_folds == folds


@pytest.mark.parametrize("folds", [13, 20])
def test_more_folds_than_the_planner_runs_are_refused_up_front(folds) -> None:
    with pytest.raises(ValidationError):
        ForecastRunRequest(dataset_id=uuid.uuid4(), max_folds=folds)
    with pytest.raises(ValidationError):
        Settings(forecast_max_folds=folds)
    with pytest.raises(ValidationError):
        FanOutConfig(frequency=MONTHLY, horizon=3, max_folds=folds)


def test_a_request_saved_before_the_limit_is_planned_at_the_limit() -> None:
    assert plan_backtest(400, 3, MONTHLY, max_folds=20).n_folds == MAX_BACKTEST_FOLDS


async def test_a_run_reports_the_folds_it_asked_for_and_the_folds_it_ran(session) -> None:
    from app.forecasting.frequency import add_periods
    from app.models.enums import RunStatus
    from app.services import dataset_service, forecast_service

    rows = ["month,units"] + [
        f"{add_periods(date(2022, 1, 1), index, MONTHLY).isoformat()},{100 + 3 * index + index % 4}"
        for index in range(36)
    ]
    dataset, _profile = await dataset_service.create_from_upload(
        session, "\n".join(rows).encode(), "units.csv", name="Units"
    )
    await session.commit()
    run = await forecast_service.create_run(
        session, dataset_id=dataset.id, name="folds", horizon=3, max_folds=12
    )
    run_id = run.id
    await session.commit()

    assert await forecast_service.execute_run(run_id) is RunStatus.COMPLETED
    session.expire_all()
    stored = await forecast_service.get_run(session, run_id)

    assert stored.options["requested_folds"] == 12
    assert 1 <= stored.options["folds"] < 12, "36 months cannot hold twelve 3-month tests"
