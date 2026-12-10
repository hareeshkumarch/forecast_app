from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.sample_data import generate_csv_bytes
from app.forecasting.backtest import BacktestPlan, run_backtest
from app.forecasting.drivers import (
    STOCKED_OUT_BELOW,
    DriverLink,
    KnownFuture,
    Vintages,
    describe,
    issue_moment,
    stocked_out,
)
from app.forecasting.engine import (
    ForecastInput,
    LeafSettings,
    SeriesInput,
    fit_leaf,
    run_forecast,
)
from app.forecasting.frequency import add_periods
from app.forecasting.models import Forecaster
from app.forecasting.preparation import impute_censored
from app.models.entities import ForecastRun, ForecastSeries
from app.models.enums import ForecastFrequency, ModelKind, RunStatus
from app.services import accuracy_service, dataset_service, forecast_service

MONTHLY = ForecastFrequency.MONTHLY
JAN, FEB, MAR = date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1)


def _at(day: int, month: int = 12, year: int = 2025) -> datetime:
    return datetime(year, month, day, tzinfo=UTC)


def _months(n: int, start: date = date(2019, 1, 1)) -> list[date]:
    return [add_periods(start, i, MONTHLY) for i in range(n)]


def test_a_vintage_reads_the_latest_version_published_by_the_moment() -> None:
    price = Vintages.of([(_at(10), FEB, 8.0), (_at(1), JAN, 10.0), (_at(1), FEB, 10.0)])

    assert price.versions == 2
    np.testing.assert_array_equal(price.known(_at(5), [JAN, FEB, MAR]), [10.0, 10.0, np.nan])
    np.testing.assert_array_equal(price.known(_at(10), [JAN, FEB, MAR]), [10.0, 8.0, np.nan])
    assert np.isnan(price.known(datetime(2025, 11, 30, tzinfo=UTC), [JAN])).all()


def test_a_held_vintage_carries_forward_and_needs_its_first_period() -> None:
    price = Vintages.of([(_at(1), JAN, 10.0), (_at(10), FEB, 8.0)])

    np.testing.assert_array_equal(price.held(_at(20), [JAN, FEB, MAR]), [10.0, 8.0, 8.0])
    np.testing.assert_array_equal(price.held(_at(5), [JAN, FEB, MAR]), [10.0, 10.0, 10.0])
    assert price.held(_at(20), [date(2025, 12, 1), JAN]) is None
    assert price.held(_at(20), []) is None


def test_a_backtest_reads_only_the_plan_published_before_its_window_closed() -> None:
    window = _months(12, date(2024, 7, 1))
    first = [(_at(15, 1, 2024), period, 10.0) for period in _months(30, date(2024, 1, 1))]
    revised = [(_at(10, 7, 2025), period, 8.0) for period in _months(6, date(2025, 7, 1))]
    plan = KnownFuture({"price": Vintages.of([*first, *revised])}, issued_at=_at(1, 8, 2025))

    assert issue_moment(window[-1], MONTHLY) == _at(1, 7, 2025)

    backtest = plan.columns(window, 6, MONTHLY, latest=False)["price"]
    assert backtest.size == 18
    assert (backtest == 10.0).all(), "the revision came after this window was issued"

    final = plan.columns(window, 6, MONTHLY, latest=True)["price"]
    np.testing.assert_array_equal(final[:12], [10.0] * 12)
    np.testing.assert_array_equal(final[12:], [8.0] * 6)

    early = KnownFuture(plan.vintages, issued_at=_at(1, 1, 2024))
    assert early.columns(window, 6, MONTHLY, latest=False) == {}, "nothing was published yet"


def test_only_periods_below_the_threshold_count_as_stocked_out() -> None:
    periods = _months(5, JAN)
    shares = [1.0, 0.95, STOCKED_OUT_BELOW, 0.5]
    availability = Vintages.of(
        [(_at(1), period, share) for period, share in zip(periods[:4], shares, strict=True)]
    )

    assert stocked_out(availability, _at(2), periods) == [False, False, False, True, False]
    assert stocked_out(availability, _at(2, 11), periods) == [False] * 5


@pytest.mark.parametrize(("share", "out"), [(0.899, True), (0.9, False), (0.901, False)])
def test_availability_counts_as_in_stock_from_exactly_ninety_percent(
    share: float, out: bool
) -> None:
    period = _months(1, JAN)
    availability = Vintages.of([(_at(1), period[0], share)])

    assert stocked_out(availability, _at(2), period) == [out]


def test_only_validation_windows_count_towards_excluded_periods() -> None:
    from app.forecasting.engine import _validation_excluded

    plan = BacktestPlan(scheme="expanding", horizon=3, cut_points=[10, 13], initial_train=10)
    censored = np.zeros(20, dtype=bool)
    censored[[2, 11, 15, 18]] = True

    assert _validation_excluded(plan, censored) == 2


def test_censored_sales_are_read_as_a_floor_on_demand() -> None:
    censored = np.array([False, False, True, False, False])

    np.testing.assert_array_equal(
        impute_censored(np.array([10.0, 12.0, 3.0, 14.0, 16.0]), censored),
        [10.0, 12.0, 13.0, 14.0, 16.0],
    )
    np.testing.assert_array_equal(
        impute_censored(np.array([10.0, 12.0, 30.0, 14.0, 16.0]), censored),
        [10.0, 12.0, 30.0, 14.0, 16.0],
    )
    np.testing.assert_array_equal(
        impute_censored(np.array([10.0, 12.0, np.nan, 14.0, 16.0]), censored),
        [10.0, 12.0, 13.0, 14.0, 16.0],
    )
    lost = np.array([1.0, 2.0])
    np.testing.assert_array_equal(impute_censored(lost, np.array([True, True])), lost)
    np.testing.assert_array_equal(impute_censored(lost, None), lost)


class _Spy(Forecaster):
    kind = ModelKind.NAIVE
    min_observations = 1

    def __init__(self, seen: list[np.ndarray]) -> None:
        self._seen = seen
        self._last = 0.0

    def fit(self, y, periods=None):  # type: ignore[no-untyped-def]
        self._seen.append(np.asarray(y, dtype=float).copy())
        self._last = float(y[-1])
        return self

    def predict(self, horizon, periods=None):  # type: ignore[no-untyped-def]
        return np.full(horizon, self._last)

    @property
    def params(self) -> dict[str, object]:
        return {}


@pytest.mark.parametrize("impute", [True, False])
def test_a_backtest_trains_on_imputed_demand_and_never_scores_a_stockout(impute: bool) -> None:
    values = np.full(24, 100.0)
    values[9], values[15] = 20.0, 10.0
    censored = np.zeros(24, dtype=bool)
    censored[[9, 15]] = True
    plan = BacktestPlan(scheme="expanding", horizon=6, cut_points=[12, 18], initial_train=12)
    seen: list[np.ndarray] = []

    result = run_backtest(
        lambda _y, _p: _Spy(seen),
        ModelKind.NAIVE,
        values,
        _months(24),
        plan,
        MONTHLY,
        censored=censored,
        impute=impute,
    )

    first, second = result.folds
    assert first.steps() == [1, 2, 3, 5, 6], "the stocked-out month is not scored"
    assert 10.0 not in first.y_true
    assert second.steps() == [1, 2, 3, 4, 5, 6]
    assert seen[0][9] == (100.0 if impute else 20.0)
    assert seen[1][15] == (100.0 if impute else 10.0)


def test_a_planned_driver_is_described_apart_from_a_leading_one() -> None:
    links = [
        DriverLink(name="price", lag=0, strength=-0.8),
        DriverLink(name="promo", lag=0, strength=0.4),
        DriverLink(name="traffic", lag=2, strength=0.5),
    ]

    sentence = describe(links, MONTHLY, "revenue")

    assert "It also read traffic from 2 months earlier" in sentence
    assert "It used the published price and promo for every period it forecast" in sentence
    assert describe([], MONTHLY, "revenue") == ""


def _priced(
    seed: int = 7, n: int = 72, horizon: int = 6
) -> tuple[list[date], np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    periods = _months(n + horizon)
    price = np.where(rng.random(n + horizon) < 0.3, 8.0, 10.0)
    sales = 400.0 - 25.0 * price + rng.normal(0.0, 3.0, n + horizon)
    return periods, price, sales


def test_a_published_plan_reaches_the_model_and_is_compared_without_it() -> None:
    periods, price, sales = _priced()
    n, horizon = 72, 6
    issued = _at(15, 6, 2025)
    plan = KnownFuture(
        {
            "price": Vintages.of(
                (
                    datetime.combine(add_periods(period, -2, MONTHLY), datetime.min.time(), UTC),
                    period,
                    value,
                )
                for period, value in zip(periods, price, strict=True)
            )
        },
        issued_at=issued,
    )

    output = run_forecast(
        ForecastInput(
            series=SeriesInput(periods=periods[:n], values=sales[:n].tolist()),
            frequency=MONTHLY,
            horizon=horizon,
            max_folds=3,
            known_future=plan,
            model_options={"candidate_models": ["gradient_boosting"]},
        )
    )

    report = output.diagnostics["planned_drivers"]
    assert report["requested"] == ["price"]
    assert report["offered"] == report["used"] == ["price"]
    assert report["versions"] == len(periods)
    assert report["without"] is not None
    assert report["with"]["wmape"] < report["without"]["wmape"]
    assert "It used the published price" in output.selection_rationale

    planned = 400.0 - 25.0 * price[n:]
    assert np.abs(np.asarray(output.point_forecast) - planned).max() < 15.0


def test_a_plan_with_no_value_for_the_start_of_history_is_not_offered() -> None:
    periods, price, sales = _priced()
    late = KnownFuture(
        {"price": Vintages.of([(_at(1, 1, 2018), period, 9.0) for period in periods[40:]])},
        issued_at=_at(15, 1, 2025),
    )

    output = run_forecast(
        ForecastInput(
            series=SeriesInput(periods=periods[:72], values=sales[:72].tolist()),
            frequency=MONTHLY,
            horizon=6,
            max_folds=2,
            known_future=late,
            model_options={"candidate_models": ["gradient_boosting"]},
        )
    )

    report = output.diagnostics["planned_drivers"]
    assert report["offered"] == report["used"] == []
    assert report["without"] is None
    assert accuracy_service._planned_driver_caveats(output.diagnostics) == [
        "price had no published value covering the whole history, or the history was too short "
        "to spend a parameter on it, so no model could read it."
    ]


def _seasonal(n: int = 60, seed: int = 3) -> tuple[list[date], np.ndarray]:
    rng = np.random.default_rng(seed)
    season = 100.0 + 20.0 * np.sin(2 * np.pi * np.arange(n) / 12)
    return _months(n), season + rng.normal(0.0, 2.0, n)


def test_a_run_reads_stockouts_as_a_floor_and_reports_both_backtests() -> None:
    periods, demand = _seasonal()
    sales = demand.copy()
    short = [30, 44, 52]
    sales[short] *= 0.3
    flags = [index in short for index in range(len(periods))]

    output = run_forecast(
        ForecastInput(
            series=SeriesInput(periods=periods, values=sales.tolist()),
            frequency=MONTHLY,
            horizon=6,
            max_folds=3,
            stocked_out=flags,
            model_options={"candidate_models": ["seasonal_naive", "ets"]},
        )
    )

    report = output.diagnostics["stockouts"]
    assert report["periods"] == 3
    assert report["first"] == periods[30].isoformat()
    assert report["last"] == periods[52].isoformat()
    assert report["below_availability"] == STOCKED_OUT_BELOW
    assert report["training_imputed"] == 3
    assert 0 <= report["validation_excluded"] <= 3
    assert report["as_recorded"] is not None
    assert report["imputed"]["wmape"] < report["as_recorded"]["wmape"]
    assert output.history_values == pytest.approx(sales.tolist())
    assert output.metrics["history_total"] == pytest.approx(float(sales.sum()))
    assert "3 period(s) were out of stock" in output.selection_rationale


def test_a_run_without_stockouts_reports_none() -> None:
    periods, demand = _seasonal()

    output = run_forecast(
        ForecastInput(
            series=SeriesInput(periods=periods, values=demand.tolist()),
            frequency=MONTHLY,
            horizon=6,
            max_folds=2,
            stocked_out=[False] * len(periods),
            model_options={"candidate_models": ["seasonal_naive"]},
        )
    )

    assert "stockouts" not in output.diagnostics
    assert "planned_drivers" not in output.diagnostics


def test_a_series_fit_imputes_its_own_stockouts() -> None:
    periods = _months(36)
    sales = np.full(36, 100.0)
    sales[-2:] = 20.0
    naive = LeafSettings(candidates=(ModelKind.NAIVE,))

    def first_step(flags: list[bool] | None) -> float:
        fit = fit_leaf(
            "one", periods, sales.tolist(), MONTHLY, 3, 2, 0.8, settings=naive, stocked_out=flags
        )
        assert fit.fitted and fit.forecast is not None
        return fit.forecast[0]

    assert first_step([False] * 34 + [True, True]) == pytest.approx(100.0)
    assert first_step(None) == pytest.approx(20.0)

    flagged = fit_leaf(
        "one", periods, sales.tolist(), MONTHLY, 3, 2, 0.8, settings=naive, stocked_out=[True] * 36
    )
    assert flagged.selection is not None and flagged.selection["stocked_out_periods"] == 36


def _csv(periods: list[date], values: np.ndarray) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["order_date", "revenue"])
    writer.writerows(
        (period.isoformat(), round(float(value), 2))
        for period, value in zip(periods, values, strict=True)
    )
    return buffer.getvalue().encode("utf-8")


async def _dataset(session: AsyncSession, periods: list[date], values: np.ndarray) -> uuid.UUID:
    dataset, _profile = await dataset_service.create_from_upload(
        session, _csv(periods, values), "priced.csv", name="Priced"
    )
    await session.commit()
    return dataset.id


def _value(name: str, period: date, value: float, published: datetime, **extra: object) -> dict:
    return {
        "name": name,
        "target_date": period.isoformat(),
        "value": value,
        "source": "pricing plan",
        "published_at": published.isoformat(),
        **extra,
    }


def _history_months(n: int = 48) -> list[date]:
    today = datetime.now(UTC).date().replace(day=1)
    return [add_periods(today, i - n, MONTHLY) for i in range(n)]


async def test_published_values_are_appended_and_never_rewritten(
    client: AsyncClient, session: AsyncSession
) -> None:
    periods = _history_months()
    dataset_id = await _dataset(session, periods, np.full(len(periods), 100.0))
    url = f"/api/datasets/{dataset_id}/drivers"
    published = datetime.now(UTC) - timedelta(days=30)
    values = [_value("price", period, 10.0, published) for period in periods[-3:]]

    created = await client.post(url, json={"kind": "known_future", "values": values})
    assert created.status_code == 201, created.text
    assert created.json() == {"added": 3, "unchanged": 0}

    again = await client.post(url, json={"kind": "known_future", "values": values})
    assert again.json() == {"added": 0, "unchanged": 3}

    rewrite = [{**values[0], "value": 9.0}]
    conflict = await client.post(url, json={"kind": "known_future", "values": rewrite})
    assert conflict.status_code == 409
    assert "later published_at" in conflict.json()["error"]["message"]

    correction = [
        {**values[0], "value": 9.0, "published_at": (published + timedelta(days=1)).isoformat()}
    ]
    assert (await client.post(url, json={"kind": "known_future", "values": correction})).json() == {
        "added": 1,
        "unchanged": 0,
    }

    listed = (await client.get(url)).json()
    assert listed == [
        {
            "name": "price",
            "kind": "known_future",
            "series": 1,
            "first_date": periods[-3].isoformat(),
            "last_date": periods[-1].isoformat(),
            "versions": 2,
            "latest_published_at": listed[0]["latest_published_at"],
            "sources": ["pricing plan"],
        }
    ]
    assert datetime.fromisoformat(listed[0]["latest_published_at"]) == published + timedelta(days=1)


@pytest.mark.parametrize(
    ("kind", "value", "published", "fragment"),
    [
        ("known_future", 10.0, timedelta(days=2), "published in the future"),
        ("availability", 1.5, timedelta(days=-2), "outside 0 to 1"),
        ("availability", -0.1, timedelta(days=-2), "outside 0 to 1"),
    ],
)
async def test_values_that_could_not_have_been_known_are_refused(
    client: AsyncClient,
    session: AsyncSession,
    kind: str,
    value: float,
    published: timedelta,
    fragment: str,
) -> None:
    periods = _history_months(24)
    dataset_id = await _dataset(session, periods, np.full(len(periods), 100.0))

    response = await client.post(
        f"/api/datasets/{dataset_id}/drivers",
        json={
            "kind": kind,
            "values": [_value("shelf", periods[-1], value, datetime.now(UTC) + published)],
        },
    )

    assert response.status_code == 422, response.text
    assert fragment in response.json()["error"]["message"]


async def test_a_name_keeps_its_kind_and_a_timestamp_needs_a_zone(
    client: AsyncClient, session: AsyncSession
) -> None:
    periods = _history_months(24)
    dataset_id = await _dataset(session, periods, np.full(len(periods), 100.0))
    url = f"/api/datasets/{dataset_id}/drivers"
    published = datetime.now(UTC) - timedelta(days=1)

    first = await client.post(
        url, json={"kind": "availability", "values": [_value("shelf", periods[-1], 1.0, published)]}
    )
    assert first.status_code == 201, first.text

    clash = await client.post(
        url, json={"kind": "known_future", "values": [_value("shelf", periods[-2], 1.0, published)]}
    )
    assert clash.status_code == 422
    assert "another kind" in clash.json()["error"]["message"]

    naive = _value("price", periods[-1], 10.0, published)
    naive["published_at"] = published.replace(tzinfo=None).isoformat()
    assert (
        await client.post(url, json={"kind": "known_future", "values": [naive]})
    ).status_code == 422


async def test_a_run_can_only_ask_for_drivers_that_were_published(
    client: AsyncClient, session: AsyncSession
) -> None:
    periods = _history_months(24)
    dataset_id = await _dataset(session, periods, np.full(len(periods), 100.0))

    response = await client.post(
        "/api/forecasts/run",
        json={"dataset_id": str(dataset_id), "horizon": 3, "known_future_drivers": ["price"]},
    )

    assert response.status_code == 422, response.text
    assert "'price' (known-future)" in response.json()["error"]["message"]


async def test_a_run_uses_what_was_published_and_reports_it(
    client: AsyncClient, session: AsyncSession
) -> None:
    n, horizon = 60, 3
    periods = _history_months(n)
    rng = np.random.default_rng(11)
    price = np.where(rng.random(n + horizon) < 0.3, 8.0, 10.0)
    sales = 400.0 - 25.0 * price[:n] + rng.normal(0.0, 3.0, n)
    short = [n - 20, n - 8]
    recorded = sales.copy()
    recorded[short] *= 0.4
    dataset_id = await _dataset(session, periods, recorded)
    url = f"/api/datasets/{dataset_id}/drivers"

    ahead = [*periods, *(add_periods(periods[-1], step, MONTHLY) for step in range(1, horizon + 1))]
    now = datetime.now(UTC)
    plan = [
        _value(
            "price",
            period,
            float(value),
            min(
                now - timedelta(hours=1),
                datetime.combine(add_periods(period, -2, MONTHLY), datetime.min.time(), UTC),
            ),
        )
        for period, value in zip(ahead, price, strict=True)
    ]
    shelf = [
        _value("shelf", period, 0.3 if index in short else 1.0, now - timedelta(hours=1))
        for index, period in enumerate(periods)
    ]
    assert (
        await client.post(url, json={"kind": "known_future", "values": plan})
    ).status_code == 201
    assert (
        await client.post(url, json={"kind": "availability", "values": shelf})
    ).status_code == 201

    run = await forecast_service.create_run(
        session,
        dataset_id=dataset_id,
        name="planned",
        horizon=horizon,
        max_folds=2,
        candidate_models=["gradient_boosting"],
        known_future_drivers=["price"],
        availability_driver="shelf",
    )
    run_id = run.id
    await session.commit()
    assert await forecast_service.execute_run(run_id) is RunStatus.COMPLETED
    session.expire_all()

    stored = (
        await session.execute(select(ForecastRun).where(ForecastRun.id == run_id))
    ).scalar_one()
    assert stored.options["known_future_drivers"] == ["price"]
    assert stored.options["planned_drivers"]["offered"] == ["price"]
    assert stored.options["stockouts"]["periods"] == 2
    assert "2 period(s) were out of stock" in (stored.selection_rationale or "")

    report = (await client.get(f"/api/forecasts/{run_id}/accuracy")).json()
    assert set(report["inputs"]) == {"planned_drivers", "stockouts"}
    assert report["inputs"]["stockouts"]["first"] == periods[short[0]].isoformat()


async def test_a_grouped_run_reads_availability_per_series(
    client: AsyncClient, session: AsyncSession
) -> None:
    dataset, _profile = await dataset_service.create_from_upload(
        session, generate_csv_bytes(), "sample.csv", name="Sample"
    )
    await session.commit()
    published = datetime.now(UTC) - timedelta(hours=1)
    europe = {"region": "Europe"}
    shelf = [
        _value("shelf", date(2025, month, 1), share, published, series=europe)
        for month, share in ((3, 0.2), (4, 0.5), (5, 1.0))
    ]
    response = await client.post(
        f"/api/datasets/{dataset.id}/drivers", json={"kind": "availability", "values": shelf}
    )
    assert response.status_code == 201, response.text

    run = await forecast_service.create_run(
        session,
        dataset_id=dataset.id,
        name="grouped",
        horizon=3,
        max_folds=1,
        group_by=["region"],
        availability_driver="shelf",
    )
    run_id = run.id
    await session.commit()
    assert await forecast_service.execute_run(run_id) is RunStatus.COMPLETED
    session.expire_all()

    leaves = {
        row.key.get("region"): row.selection or {}
        for row in (
            await session.execute(select(ForecastSeries).where(ForecastSeries.run_id == run_id))
        ).scalars()
        if row.key
    }
    assert leaves["Europe"]["stocked_out_periods"] == 2
    assert all(
        "stocked_out_periods" not in leaves[region] for region in leaves if region != "Europe"
    )
