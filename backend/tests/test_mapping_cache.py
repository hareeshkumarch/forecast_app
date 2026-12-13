from __future__ import annotations

from datetime import date
from pathlib import Path

import polars as pl
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import mapping_cache
from app.datasets import coercion
from app.models.entities import Dataset
from app.services import dataset_service, mapping_service

HEADERS = [
    "region",
    "product category",
    "units_sold",
    "2024-01",
    "2024-02",
    "Jan 2024",
    "2024Q3",
    "FY24 P2",
    "store 12",
    "",
]


def _panel(months: int = 18) -> bytes:
    lines = ["month,sales,units,region"]
    for step in range(months):
        period = date(2023 + step // 12, step % 12 + 1, 1).isoformat()
        lines.extend(
            f"{period},{100 + step + offset},{10 + offset},r{offset}" for offset in range(2)
        )
    return ("\n".join(lines) + "\n").encode("utf-8")


async def _upload(session: AsyncSession, payload: bytes | None = None) -> Dataset:
    dataset, _profile = await dataset_service.create_from_upload(
        session, payload or _panel(), "panel.csv", name="panel.csv"
    )
    await session.commit()
    return dataset


def _mapping() -> dict[str, object]:
    return {
        "date_col": "month",
        "target_col": "sales",
        "series_keys": ["region"],
        "covariates": ["units"],
        "frequency": "monthly",
    }


def _read_one_way_at_a_time(names: list[str]) -> dict[str, date]:
    found: dict[str, date] = {}
    for name in names:
        parsed = coercion.parse_dates(pl.Series("header", [str(name)]), name_suggests_date=False)
        if parsed is None:
            continue
        values = parsed.values.drop_nulls()
        if values.len():
            found[name] = values[0]
    return found


class TestTextThatCannotBeADate:
    def test_text_without_a_digit_is_not_tried_against_any_layout(self, monkeypatch) -> None:
        def tried(*_args, **_kwargs):
            raise AssertionError("no layout can match text that has no digit in it")

        monkeypatch.setattr(coercion, "_try_format", tried)
        monkeypatch.setattr(coercion, "_period_dates", tried)

        assert coercion.parse_dates(pl.Series("region", ["North", "South", None, "East"])) is None

    @pytest.mark.parametrize(
        ("values", "layout"),
        [
            (["2024-01-31", "2024-02-29"], "YYYY-MM-DD"),
            (["Jan 2024", "Feb 2024"], "Mon YYYY"),
            (["2024Q1", "2024Q2"], "YYYYQn"),
        ],
    )
    def test_text_with_digits_is_still_read(self, values: list[str], layout: str) -> None:
        parsed = coercion.parse_dates(pl.Series("when", values))

        assert parsed is not None
        assert parsed.layout == layout
        assert parsed.matched == len(values)


class TestHeadersAreReadOnce:
    def test_headers_read_the_same_as_they_did_one_at_a_time(self) -> None:
        coercion._header_period.cache_clear()

        assert coercion.period_columns(HEADERS) == _read_one_way_at_a_time(HEADERS)

    def test_a_header_already_read_is_not_read_again(self, monkeypatch) -> None:
        coercion._header_period.cache_clear()
        first = coercion.period_columns(HEADERS)

        def read_again(*_args, **_kwargs):
            raise AssertionError("this header was read a moment ago")

        monkeypatch.setattr(coercion, "parse_dates", read_again)

        assert coercion.period_columns(HEADERS) == first

    def test_a_different_fiscal_year_reads_fiscal_headers_afresh(self, monkeypatch) -> None:
        coercion._header_period.cache_clear()
        monkeypatch.setattr(coercion, "_fiscal_start_month", lambda: 1)
        january = coercion.period_columns(["FY24 P2"])
        monkeypatch.setattr(coercion, "_fiscal_start_month", lambda: 4)
        april = coercion.period_columns(["FY24 P2"])

        assert january["FY24 P2"] != april["FY24 P2"]


class TestAProposalIsWorkedOutOnce:
    async def test_asking_twice_reads_the_table_once(self, client, session: AsyncSession) -> None:
        dataset = await _upload(session)

        first = await client.get(f"/api/datasets/{dataset.id}/mapping")
        second = await client.get(f"/api/datasets/{dataset.id}/mapping")

        assert first.status_code == 200, first.text
        assert second.json() == first.json()
        assert (mapping_cache.stats.misses, mapping_cache.stats.hits) == (1, 1)

    async def test_an_accepted_mapping_shows_up_on_the_next_read(
        self, client, session: AsyncSession
    ) -> None:
        dataset = await _upload(session)
        before = (await client.get(f"/api/datasets/{dataset.id}/mapping")).json()

        accepted = await client.post(f"/api/datasets/{dataset.id}/mapping", json=_mapping())
        after = (await client.get(f"/api/datasets/{dataset.id}/mapping")).json()

        assert accepted.status_code == 200, accepted.text
        assert after != before, "the remembered mapping was hidden behind the older answer"
        assert mapping_cache.stats.misses == 2

    async def test_a_rewritten_table_is_read_again(self, session: AsyncSession) -> None:
        dataset = await _upload(session)
        await mapping_service.proposal_for(session, dataset.id)

        path = Path(dataset.parquet_path or "")
        frame = pl.read_parquet(path)
        frame.vstack(frame.head(2)).write_parquet(path)
        await mapping_service.proposal_for(session, dataset.id)

        assert mapping_cache.stats.misses == 2

    async def test_a_caller_cannot_alter_what_the_next_caller_is_given(
        self, session: AsyncSession
    ) -> None:
        dataset = await _upload(session)

        first = await mapping_service.proposal_for(session, dataset.id)
        kept = list(first.series_keys)
        first.series_keys.append("not-a-column")
        second = await mapping_service.proposal_for(session, dataset.id)

        assert second.series_keys == kept

    async def test_ignoring_memory_is_kept_apart_from_using_it(
        self, client, session: AsyncSession
    ) -> None:
        dataset = await _upload(session)
        await client.post(f"/api/datasets/{dataset.id}/mapping", json=_mapping())

        remembered = await mapping_service.proposal_for(session, dataset.id)
        fresh = await mapping_service.proposal_for(session, dataset.id, use_memory=False)

        assert remembered.source != fresh.source
        assert mapping_cache.stats.misses == 2


class TestCoverageIsWorkedOutOnce:
    async def test_a_table_with_a_covariate_still_gets_its_grid(
        self, client, session: AsyncSession
    ) -> None:
        dataset = await _upload(session)
        proposal = await mapping_service.proposal_for(session, dataset.id)
        assert proposal.covariates, "this table is meant to carry a covariate"

        response = await client.get(f"/api/datasets/{dataset.id}/coverage")

        assert response.status_code == 200, response.text
        assert response.json()["series_total"] == 2

    async def test_the_same_grid_is_not_built_twice(self, session: AsyncSession) -> None:
        dataset = await _upload(session)

        first = await mapping_service.coverage_for(session, dataset.id)
        again = await mapping_service.coverage_for(session, dataset.id)
        narrower = await mapping_service.coverage_for(session, dataset.id, max_series=1)

        assert again.periods == first.periods
        assert len(narrower.rows) == 1
        assert (mapping_cache.stats.misses, mapping_cache.stats.hits) == (2, 1)
