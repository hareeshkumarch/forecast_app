from __future__ import annotations

from datetime import date, timedelta

import polars as pl
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import MAX_GROUPING_DEPTH
from app.core.errors import ValidationError
from app.forecasting.frequency import add_periods
from app.models.entities import Dataset, SchemaMapping
from app.models.enums import ForecastFrequency
from app.schema.contract import ROLE_DIMENSION
from app.schema.keys import resolve_keys
from app.schema.resolve import propose, recalled_frequency
from app.services import dataset_service, forecast_service, mapping_service

DIMENSIONS = ["region", "channel", "store", "segment", "brand", "market", "flavour", "variant"]
MONTHLY = ForecastFrequency.MONTHLY


def _panel(months: int = 24) -> bytes:
    lines = ["month,sales,units," + ",".join(DIMENSIONS)]
    for step in range(months):
        period = add_periods(date(2023, 1, 1), step, MONTHLY).isoformat()
        for series in range(2):
            names = ",".join(
                f"{name[:2]}{(series + offset) % 2}" for offset, name in enumerate(DIMENSIONS)
            )
            lines.append(f"{period},{100 + step + series},{10 + series},{names}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _daily(days: int = 120) -> bytes:
    lines = ["day,sales,region"]
    for step in range(days):
        stamp = (date(2024, 1, 1) + timedelta(days=step)).isoformat()
        lines.extend(f"{stamp},{50 + step % 7 + offset},r{offset}" for offset in range(2))
    return ("\n".join(lines) + "\n").encode("utf-8")


async def _upload(session: AsyncSession, payload: bytes, name: str = "panel.csv") -> Dataset:
    dataset, _profile = await dataset_service.create_from_upload(session, payload, name, name=name)
    await session.commit()
    return dataset


def _mapping(**changes: object) -> dict[str, object]:
    return {
        "date_col": "month",
        "target_col": "sales",
        "series_keys": ["region"],
        "covariates": ["units"],
        "frequency": "monthly",
        **changes,
    }


async def _memory_rows(session: AsyncSession) -> int:
    return int(await session.scalar(select(func.count()).select_from(SchemaMapping)) or 0)


class TestRolesAreCheckedBeforeAnythingIsSaved:
    @pytest.mark.parametrize(
        ("changes", "fragment"),
        [
            ({"date_col": "sales", "target_col": "month"}, "date column has to hold dates"),
            ({"covariates": ["channel"]}, "covariate column has to hold numbers"),
            ({"target_col": "channel"}, "target column has to hold numbers"),
        ],
    )
    async def test_a_column_of_the_wrong_kind_is_refused_and_nothing_is_remembered(
        self, client, session: AsyncSession, changes: dict[str, object], fragment: str
    ) -> None:
        dataset = await _upload(session, _panel())
        dataset_id = dataset.id

        response = await client.post(
            f"/api/datasets/{dataset_id}/mapping", json=_mapping(**changes)
        )

        assert response.status_code == 422, response.text
        assert fragment in response.text
        assert await _memory_rows(session) == 0
        session.expire_all()
        stored = await session.get(Dataset, dataset_id)
        assert stored is not None
        assert stored.run_defaults is None
        assert stored.time_column == "month"

    @pytest.mark.parametrize(
        "changes",
        [
            {"series_keys": ["month"]},
            {"series_keys": ["sales", "region"]},
            {"series_keys": ["region", "region"]},
            {"covariates": ["units", "units"]},
        ],
    )
    async def test_overlapping_or_repeated_roles_are_refused(
        self, client, session: AsyncSession, changes: dict[str, object]
    ) -> None:
        dataset = await _upload(session, _panel())

        response = await client.post(
            f"/api/datasets/{dataset.id}/mapping", json=_mapping(**changes)
        )

        assert response.status_code == 422, response.text
        assert await _memory_rows(session) == 0

    async def test_a_valid_mapping_is_still_accepted(self, client, session: AsyncSession) -> None:
        dataset = await _upload(session, _panel())

        response = await client.post(f"/api/datasets/{dataset.id}/mapping", json=_mapping())

        assert response.status_code == 200, response.text
        assert await _memory_rows(session) == 1


class TestOneGroupingDepthEverywhere:
    async def test_the_deepest_allowed_keys_survive_from_the_mapping_into_the_run(
        self, client, session: AsyncSession
    ) -> None:
        dataset = await _upload(session, _panel())
        dataset_id = dataset.id
        keys = DIMENSIONS[:MAX_GROUPING_DEPTH]

        accepted = await client.post(
            f"/api/datasets/{dataset_id}/mapping", json=_mapping(series_keys=keys)
        )
        assert accepted.status_code == 200, accepted.text
        defaults = (await client.get(f"/api/datasets/{dataset_id}")).json()["run_defaults"]
        assert defaults["group_by"] == keys

        session.expire_all()
        run = await forecast_service.create_run(
            session, dataset_id=dataset_id, horizon=3, group_by=defaults["group_by"]
        )

        assert run.group_by == keys

    @pytest.mark.parametrize("width", [MAX_GROUPING_DEPTH + 1, len(DIMENSIONS)])
    async def test_a_wider_mapping_is_refused_at_acceptance(
        self, client, session: AsyncSession, width: int
    ) -> None:
        dataset = await _upload(session, _panel())

        response = await client.post(
            f"/api/datasets/{dataset.id}/mapping",
            json=_mapping(series_keys=DIMENSIONS[:width], covariates=[]),
        )

        assert response.status_code == 422, response.text
        assert await _memory_rows(session) == 0

    async def test_a_wider_grain_is_refused_by_the_api_and_the_service(
        self, client, session: AsyncSession
    ) -> None:
        dataset = await _upload(session, _panel())
        dataset_id = dataset.id

        response = await client.post(
            "/api/forecasts/run",
            json={
                "dataset_id": str(dataset_id),
                "horizon": 3,
                "group_by": DIMENSIONS[: MAX_GROUPING_DEPTH + 1],
            },
        )
        assert response.status_code == 422, response.text

        with pytest.raises(ValidationError, match=f"at most {MAX_GROUPING_DEPTH} columns"):
            await forecast_service.create_run(
                session,
                dataset_id=dataset_id,
                horizon=3,
                group_by=DIMENSIONS[: MAX_GROUPING_DEPTH + 1],
            )

    async def test_a_saved_mapping_wider_than_a_run_asks_instead_of_dropping_keys(
        self, client, session: AsyncSession
    ) -> None:
        dataset = await _upload(session, _panel())
        frame = pl.read_parquet(dataset.parquet_path)
        proposal, _ = propose(frame)
        proposal.date_col, proposal.target_col = "month", "sales"
        proposal.series_keys = DIMENSIONS[: MAX_GROUPING_DEPTH + 1]
        await mapping_service.remember(session, proposal, frame)
        await session.commit()

        recalled = (await client.get(f"/api/datasets/{dataset.id}/mapping")).json()

        assert recalled["source"] == "remembered"
        assert recalled["series_keys"] == DIMENSIONS[: MAX_GROUPING_DEPTH + 1]
        assert "remembered_keys_too_deep" in [warning["code"] for warning in recalled["warnings"]]
        assert recalled["needs_confirmation"] is True

    def test_inference_never_proposes_more_keys_than_a_run_can_take(self) -> None:
        width = MAX_GROUPING_DEPTH + 1
        dates = [date(2024, 1, 1) + timedelta(weeks=week) for week in range(3)]
        rows = [
            {"week": day, **{f"d{bit}": f"v{(combo >> bit) & 1}" for bit in range(width)}, "y": 1.0}
            for day in dates
            for combo in range(2**width)
        ]

        resolution = resolve_keys(pl.DataFrame(rows), "week", [f"d{bit}" for bit in range(width)])

        assert len(resolution.series_keys) <= MAX_GROUPING_DEPTH
        assert resolution.duplicate_rows > 0


def _ranked_frame(*, separating_variant: bool) -> pl.DataFrame:
    weeks = [date(2024, 1, 1) + timedelta(weeks=week) for week in range(4)]
    rows = []
    for index, week in enumerate(weeks):
        for series in range(6):
            rows.append(
                {
                    "week": week.isoformat(),
                    "region": ["N", "S"][index % 2],
                    "channel": ["web", "shop"][(index // 2) % 2],
                    "store": ["s1", "s2"][index % 2],
                    "segment": ["x", "y"][(index // 2) % 2],
                    "brand": ["b1", "b2"][index % 2],
                    "flavour": ["f1", "f2"][series % 2] if not separating_variant else "plain",
                    "market": ["m1", "m2"][(index // 2) % 2],
                    "variant": f"v{series}" if separating_variant else f"v{series // 2}",
                    "units_sold": 10 + series + index,
                }
            )
    frame = pl.DataFrame(rows)
    return frame.drop("market") if not separating_variant else frame.drop("flavour")


class TestTheKeySearchBudget:
    def test_a_seventh_ranked_column_that_identifies_the_series_is_found(self) -> None:
        proposal, _ = propose(_ranked_frame(separating_variant=True))

        ranked = [candidate.column for candidate in proposal.candidates[ROLE_DIMENSION]]
        assert ranked.index("variant") == 6
        assert proposal.series_keys == ["variant"]
        assert proposal.requires_aggregation_choice is False
        assert not [warning for warning in proposal.warnings if warning.code == "duplicate_grain"]

    def test_columns_left_out_of_the_combined_search_are_named(self) -> None:
        proposal, _ = propose(_ranked_frame(separating_variant=False))

        codes = {warning.code: warning for warning in proposal.warnings}
        assert "duplicate_grain" in codes
        assert "every dimension" not in codes["duplicate_grain"].message
        assert codes["key_search_limited"].columns == ("variant",)
        assert proposal.needs_confirmation is True


class TestRememberedFrequencyIsCheckedAgainstTheFile:
    def test_the_same_frequency_is_reused_quietly(self) -> None:
        assert recalled_frequency("monthly", MONTHLY) == (MONTHLY, None)

    def test_a_coarser_saved_frequency_is_kept_but_flagged(self) -> None:
        frequency, conflict = recalled_frequency("monthly", ForecastFrequency.DAILY)

        assert frequency is MONTHLY
        assert conflict is not None and conflict.code == "remembered_frequency_coarser"

    def test_a_finer_saved_frequency_gives_way_to_the_file(self) -> None:
        frequency, conflict = recalled_frequency("weekly", MONTHLY)

        assert frequency is MONTHLY
        assert conflict is not None and conflict.code == "remembered_frequency_too_fine"

    def test_a_file_without_a_readable_cadence_takes_the_saved_one(self) -> None:
        assert recalled_frequency("weekly", None) == (ForecastFrequency.WEEKLY, None)
        assert recalled_frequency(None, MONTHLY) == (MONTHLY, None)

    async def test_a_daily_file_does_not_silently_inherit_a_monthly_mapping(
        self, client, session: AsyncSession
    ) -> None:
        first = await _upload(session, _daily(), "daily.csv")
        accepted = await client.post(
            f"/api/datasets/{first.id}/mapping",
            json={
                "date_col": "day",
                "target_col": "sales",
                "series_keys": ["region"],
                "frequency": "monthly",
            },
        )
        assert accepted.status_code == 200, accepted.text

        second = await _upload(session, _daily(150), "daily-again.csv")
        recalled = (await client.get(f"/api/datasets/{second.id}/mapping")).json()

        assert second.frequency is MONTHLY
        assert recalled["frequency"] == "monthly"
        assert "remembered_frequency_coarser" in [w["code"] for w in recalled["warnings"]]
        assert recalled["needs_confirmation"] is True

    async def test_a_monthly_file_is_not_forced_onto_a_finer_saved_frequency(
        self, client, session: AsyncSession
    ) -> None:
        first = await _upload(session, _panel(), "monthly.csv")
        accepted = await client.post(
            f"/api/datasets/{first.id}/mapping", json=_mapping(frequency="weekly")
        )
        assert accepted.status_code == 200, accepted.text

        second = await _upload(session, _panel(30), "monthly-again.csv")
        recalled = (await client.get(f"/api/datasets/{second.id}/mapping")).json()

        assert second.frequency is MONTHLY
        assert recalled["frequency"] == "monthly"
        assert "remembered_frequency_too_fine" in [w["code"] for w in recalled["warnings"]]
