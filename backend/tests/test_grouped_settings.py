from __future__ import annotations

import json
import uuid
from datetime import date

import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.sample_data import generate_csv_bytes
from app.forecasting.engine import (
    SEGMENT_CANDIDATES,
    ForecastInput,
    LeafFit,
    LeafSettings,
    SegmentInput,
    SeriesInput,
    fit_leaf,
    run_forecast,
)
from app.forecasting.frequency import add_periods
from app.forecasting.selection import metric_weights_for
from app.models.entities import ForecastRun, ForecastSeries
from app.models.enums import ForecastFrequency, GapFill, ModelKind, RunStatus
from app.services import dataset_service, forecast_service, series_service

MONTHLY = ForecastFrequency.MONTHLY


def _calendar(n: int) -> list[date]:
    return [add_periods(date(2021, 1, 1), i, MONTHLY) for i in range(n)]


def _seasonal(n: int = 36, base: float = 500.0) -> list[float]:
    t = np.arange(n)
    return [float(v) for v in base + 4.0 * t + 60.0 * np.sin(2 * np.pi * t / 12)]


def _fit(settings: LeafSettings | None, values: list[float] | None = None) -> LeafFit:
    series = values or _seasonal()
    return fit_leaf("North", _calendar(len(series)), series, MONTHLY, 3, 2, 0.8, None, settings)


def test_a_group_is_trained_only_on_the_models_the_run_allowed() -> None:
    fit = _fit(LeafSettings(candidates=(ModelKind.THETA,)))

    assert fit.fitted
    assert fit.model is ModelKind.THETA
    assert fit.selection is not None
    assert fit.selection["candidates"] == ["theta"]


def test_a_different_roster_gives_the_group_a_different_forecast() -> None:
    naive = _fit(LeafSettings(candidates=(ModelKind.NAIVE,)))
    seasonal = _fit(LeafSettings(candidates=(ModelKind.SEASONAL_NAIVE,)))

    assert naive.model is ModelKind.NAIVE
    assert seasonal.model is ModelKind.SEASONAL_NAIVE
    assert naive.forecast != seasonal.forecast


def test_the_group_records_the_scoring_weights_it_was_judged_by() -> None:
    explicit = _fit(LeafSettings(metric_weights={"mae": 1.0}, complexity_penalty_scale=0.0))
    default = _fit(None)

    assert explicit.selection is not None and default.selection is not None
    assert explicit.selection["metric_weights"] == {"mae": 1.0}
    assert explicit.selection["complexity_penalty_scale"] == 0.0
    assert default.selection["metric_weights"] == metric_weights_for(False)
    assert default.selection["candidates"] == [kind.value for kind in SEGMENT_CANDIDATES]


def test_a_roster_of_models_no_group_can_fit_falls_back_to_the_standard_one() -> None:
    settings = LeafSettings.chosen(["sarimax", "prophet"], None, None)

    assert settings.candidates == SEGMENT_CANDIDATES


def test_the_group_roster_keeps_what_it_can_fit_and_names_what_it_cannot() -> None:
    overrides = forecast_service.RunOverrides(
        candidate_models=["THETA", "sarimax", "ets"], sarimax_order=[1, 1, 1]
    )

    settings = LeafSettings.chosen(overrides.candidate_models, None, None)

    assert settings.candidates == (ModelKind.THETA, ModelKind.ETS)
    assert series_service._total_only(overrides) == ["sarimax_order", "candidate_models: sarimax"]


def test_settings_survive_being_written_down_and_read_back() -> None:
    settings = LeafSettings(
        candidates=(ModelKind.NAIVE, ModelKind.CROSTON),
        metric_weights={"wmape": 0.7, "mae": 0.3},
        complexity_penalty_scale=0.5,
    )

    assert LeafSettings.from_dict(json.loads(json.dumps(settings.to_dict()))) == settings
    assert LeafSettings.from_dict(None) == LeafSettings()


def _gappy_leaf(label: str) -> SegmentInput:
    values = _seasonal()
    values[20] = float("nan")
    return SegmentInput(
        label=label,
        current_total=float(np.nansum(values[-12:])),
        prior_total=float(np.nansum(values[-24:-12])),
        series=values[-12:],
        periods=_calendar(len(values)),
        values=values,
        key={"region": label},
    )


def _plan(leaves: list[SegmentInput], **overrides: object) -> series_service.GroupedPlan:
    return series_service.GroupedPlan(
        leaves=leaves,
        group_by=["region"],
        frequency=MONTHLY,
        horizon=3,
        max_folds=2,
        confidence_level=0.8,
        total_path=[1000.0, 1000.0, 1000.0],
        forecast_periods=[date(2024, 1, 1), date(2024, 2, 1), date(2024, 3, 1)],
        **overrides,  # type: ignore[arg-type]
    )


def _through_a_broker(plan: series_service.GroupedPlan) -> list[LeafFit]:
    job = json.loads(json.dumps(series_service._chunk_job(uuid.uuid4(), plan, plan.leaves, None)))
    returned = json.loads(json.dumps(series_service.run_chunk_job(job)))
    return [LeafFit.from_dict(row) for row in returned]


def test_a_worker_applies_the_run_settings_it_was_sent() -> None:
    plan = _plan(
        [_gappy_leaf("North"), _gappy_leaf("South")],
        gap_fill=GapFill.INTERPOLATE,
        winsorise_sigmas=3.0,
        leaf_settings=LeafSettings(candidates=(ModelKind.NAIVE,), metric_weights={"mae": 1.0}),
    )

    job = series_service._chunk_job(uuid.uuid4(), plan, plan.leaves, None)
    fits = _through_a_broker(plan)

    assert job["gap_fill"] == "interpolate"
    assert job["winsorise_sigmas"] == 3.0
    assert all(fit.fitted for fit in fits), "the gap is filled the way the run asked"
    assert {fit.model for fit in fits} == {ModelKind.NAIVE}
    assert all(fit.selection and fit.selection["metric_weights"] == {"mae": 1.0} for fit in fits)


async def test_a_worker_and_the_api_process_fit_a_group_the_same_way() -> None:
    plan = _plan(
        [_gappy_leaf("North")],
        gap_fill=GapFill.INTERPOLATE,
        leaf_settings=LeafSettings(candidates=(ModelKind.THETA, ModelKind.NAIVE)),
    )

    remote = _through_a_broker(plan)
    here = await series_service._fit_here(uuid.uuid4(), plan)

    assert [fit.to_dict() for fit in remote] == [fit.to_dict() for fit in here]


def test_a_region_breakdown_is_trained_on_the_run_choices() -> None:
    north, south = _seasonal(base=600.0), _seasonal(base=300.0)
    total = [a + b for a, b in zip(north, south, strict=True)]
    calendar = _calendar(len(total))

    def region(label: str, values: list[float]) -> SegmentInput:
        return SegmentInput(
            label=label,
            current_total=sum(values[-12:]),
            prior_total=sum(values[-24:-12]),
            series=values[-12:],
            periods=calendar,
            values=values,
        )

    output = run_forecast(
        ForecastInput(
            series=SeriesInput(periods=calendar, values=total),
            frequency=MONTHLY,
            horizon=3,
            max_folds=2,
            regions=[region("North", north), region("South", south)],
            model_options={"candidate_models": ["naive", "theta"]},
        )
    )

    assert output.diagnostics["segment_settings"]["candidates"] == ["naive", "theta"]
    assert {row.model for row in output.regions if row.model} <= {"naive", "theta"}
    assert any(row.model for row in output.regions)


async def _completed(session: AsyncSession, **options: object) -> uuid.UUID:
    dataset, _profile = await dataset_service.create_from_upload(
        session, generate_csv_bytes(), "panel.csv", name="Panel"
    )
    await session.commit()
    run = await forecast_service.create_run(
        session,
        dataset_id=dataset.id,
        name="grouped",
        horizon=3,
        max_folds=1,
        group_by=["region"],
        **options,  # type: ignore[arg-type]
    )
    run_id = run.id
    await session.commit()

    assert await forecast_service.execute_run(run_id) is RunStatus.COMPLETED
    session.expire_all()
    return run_id


async def test_a_grouped_run_trains_each_group_on_the_run_choices(session: AsyncSession) -> None:
    run_id = await _completed(
        session,
        candidate_models=["theta", "naive", "sarimax"],
        metric_weights={"mae": 1.0},
    )

    leaves = (
        (
            await session.execute(
                select(ForecastSeries).where(
                    ForecastSeries.run_id == run_id, ForecastSeries.level == 1
                )
            )
        )
        .scalars()
        .all()
    )
    run = await session.get(ForecastRun, run_id)

    assert leaves
    fitted = [leaf for leaf in leaves if leaf.selection is not None]
    assert fitted, "every fitted group says what it was trained on"
    assert all(leaf.selection["candidates"] == ["naive", "theta"] for leaf in fitted)
    assert all(leaf.selection["metric_weights"] == {"mae": 1.0} for leaf in fitted)
    assert {leaf.model for leaf in fitted} <= {ModelKind.NAIVE, ModelKind.THETA}

    assert run is not None
    grouped = run.options["grouped_settings"]
    assert grouped["per_group"]["candidates"] == ["naive", "theta"]
    assert grouped["total_only"] == ["candidate_models: sarimax"]


async def test_the_series_listing_shows_each_group_settings(client, session: AsyncSession) -> None:
    run_id = await _completed(session, candidate_models=["naive", "seasonal_naive"])

    response = await client.get(f"/api/forecasts/{run_id}/series", params={"limit": 50})
    assert response.status_code == 200, response.text
    rows = [row for row in response.json()["rows"] if row["level"] == 1]

    assert rows
    assert all(
        row["selection"]["candidates"] == ["naive", "seasonal_naive"]
        for row in rows
        if row["selection"] is not None
    )
