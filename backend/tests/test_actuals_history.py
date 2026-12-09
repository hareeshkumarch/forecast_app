from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.append_only import AppendOnlyViolation
from app.models.entities import ActualsFeed, Dataset
from app.models.enums import DatasetStatus, ForecastFrequency, MeasureAggregation
from app.services import actuals_service as actuals
from app.services.actuals_service import Reading, series_key

JANUARY = date(2026, 1, 5)
FEBRUARY = date(2026, 2, 2)

FIXTURE_DATASET = uuid.UUID("5e1f0000-0000-4000-8000-00000000ac75")

FIRST_READ = datetime(2026, 2, 9, 9, 0, tzinfo=UTC)
RESTATEMENT = datetime(2026, 3, 9, 9, 0, tzinfo=UTC)


async def _feed(session: AsyncSession, target: str = "revenue") -> ActualsFeed:
    dataset = await session.get(Dataset, FIXTURE_DATASET)
    if dataset is None:
        dataset = Dataset(id=FIXTURE_DATASET, name="actuals fixture", status=DatasetStatus.READY)
        session.add(dataset)
        await session.flush()
    feed = ActualsFeed(
        dataset_id=dataset.id,
        name=f"{target} actuals",
        time_column="date",
        target_column=target,
        frequency=ForecastFrequency.MONTHLY,
        aggregation=MeasureAggregation.SUM,
    )
    session.add(feed)
    await session.flush()
    return feed


class TestARestatementIsAddedNotSubstituted:
    async def test_both_readings_survive(self, session: AsyncSession) -> None:
        feed = await _feed(session)

        await actuals.record(session, feed, [Reading("", JANUARY, 1200.0)], revised_at=FIRST_READ)
        await actuals.record(session, feed, [Reading("", JANUARY, 1340.0)], revised_at=RESTATEMENT)
        await session.commit()

        history = await actuals.revisions(session, feed, "", JANUARY)

        assert [row.value for row in history] == [1200.0, 1340.0]
        assert [row.revised_at.replace(tzinfo=UTC) for row in history] == [FIRST_READ, RESTATEMENT]

    async def test_scoring_replays_what_the_run_was_scored_against(
        self, session: AsyncSession
    ) -> None:
        feed = await _feed(session)
        await actuals.record(session, feed, [Reading("", JANUARY, 1200.0)], revised_at=FIRST_READ)
        await actuals.record(session, feed, [Reading("", JANUARY, 1340.0)], revised_at=RESTATEMENT)
        await session.commit()

        scored_then = await actuals.current(session, feed, as_of=FIRST_READ)
        believed_now = await actuals.current(session, feed)

        assert scored_then[("", JANUARY)] == 1200.0
        assert believed_now[("", JANUARY)] == 1340.0

    async def test_a_reading_recorded_after_the_moment_asked_about_is_invisible(
        self, session: AsyncSession
    ) -> None:
        feed = await _feed(session)
        await actuals.record(session, feed, [Reading("", JANUARY, 1200.0)], revised_at=RESTATEMENT)
        await session.commit()

        assert await actuals.current(session, feed, as_of=FIRST_READ) == {}

    async def test_a_reading_cannot_be_edited_once_written(self, session: AsyncSession) -> None:
        feed = await _feed(session)
        await actuals.record(session, feed, [Reading("", JANUARY, 1200.0)], revised_at=FIRST_READ)
        await session.commit()

        history = await actuals.revisions(session, feed, "", JANUARY)
        history[0].value = 9999.0

        with pytest.raises(AppendOnlyViolation, match="actual_observations"):
            await session.flush()

    async def test_a_reading_cannot_be_deleted(self, session: AsyncSession) -> None:
        feed = await _feed(session)
        await actuals.record(session, feed, [Reading("", JANUARY, 1200.0)], revised_at=FIRST_READ)
        await session.commit()

        history = await actuals.revisions(session, feed, "", JANUARY)
        await session.delete(history[0])

        with pytest.raises(AppendOnlyViolation, match="actual_observations"):
            await session.flush()


class TestReUploadingTheSameFile:
    async def test_an_unchanged_number_does_not_manufacture_a_revision(
        self, session: AsyncSession
    ) -> None:
        feed = await _feed(session)
        batch = [Reading("", JANUARY, 1200.0), Reading("", FEBRUARY, 900.0)]

        first = await actuals.record(session, feed, batch, revised_at=FIRST_READ)
        second = await actuals.record(session, feed, batch, revised_at=RESTATEMENT)
        await session.commit()

        assert first == 2
        assert second == 0
        assert len(await actuals.revisions(session, feed, "", JANUARY)) == 1

    async def test_only_the_numbers_that_moved_are_written(self, session: AsyncSession) -> None:
        feed = await _feed(session)
        await actuals.record(
            session,
            feed,
            [Reading("", JANUARY, 1200.0), Reading("", FEBRUARY, 900.0)],
            revised_at=FIRST_READ,
        )

        written = await actuals.record(
            session,
            feed,
            [Reading("", JANUARY, 1200.0), Reading("", FEBRUARY, 950.0)],
            revised_at=RESTATEMENT,
        )
        await session.commit()

        assert written == 1
        assert len(await actuals.revisions(session, feed, "", JANUARY)) == 1
        assert len(await actuals.revisions(session, feed, "", FEBRUARY)) == 2


class TestWhichPeriodsNeedRescoring:
    async def test_restatements_since_a_moment_are_listed(self, session: AsyncSession) -> None:
        feed = await _feed(session)
        await actuals.record(
            session,
            feed,
            [Reading("", JANUARY, 1200.0), Reading("", FEBRUARY, 900.0)],
            revised_at=FIRST_READ,
        )
        await actuals.record(session, feed, [Reading("", JANUARY, 1340.0)], revised_at=RESTATEMENT)
        await session.commit()

        moved = await actuals.restated_since(session, feed, FIRST_READ)

        assert moved == [("", JANUARY)]


class TestSeriesKeysAreStable:
    def test_the_same_grain_keys_the_same_way_whatever_order_it_was_built_in(self) -> None:
        assert series_key({"region": "North", "channel": "Retail"}) == series_key(
            {"channel": "Retail", "region": "North"}
        )

    def test_the_whole_business_total_has_an_empty_key(self) -> None:
        assert series_key(None) == ""
        assert series_key({}) == ""

    def test_different_grains_do_not_collide(self) -> None:
        assert series_key({"region": "North"}) != series_key({"region": "South"})
        assert series_key({"region": "North"}) != series_key({"channel": "North"})

    async def test_two_series_in_one_dataset_are_kept_apart(self, session: AsyncSession) -> None:
        feed = await _feed(session)
        north = series_key({"region": "North"})
        south = series_key({"region": "South"})

        await actuals.record(
            session,
            feed,
            [Reading(north, JANUARY, 700.0), Reading(south, JANUARY, 500.0)],
            revised_at=FIRST_READ,
        )
        await session.commit()

        in_force = await actuals.current(session, feed)

        assert in_force[(north, JANUARY)] == 700.0
        assert in_force[(south, JANUARY)] == 500.0


class TestEachMeasureKeepsItsOwnFeed:
    async def test_two_measures_on_one_dataset_do_not_restate_each_other(
        self, session: AsyncSession
    ) -> None:
        revenue = await _feed(session, "revenue")
        units = await _feed(session, "units")

        await actuals.record(
            session, revenue, [Reading("", JANUARY, 1200.0)], revised_at=FIRST_READ
        )
        await actuals.record(session, units, [Reading("", JANUARY, 40.0)], revised_at=RESTATEMENT)
        await session.commit()

        assert await actuals.restated_since(session, revenue, FIRST_READ) == []
        assert len(await actuals.revisions(session, revenue, "", JANUARY)) == 1
        assert (await actuals.current(session, units))[("", JANUARY)] == 40.0
