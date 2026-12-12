from __future__ import annotations

from datetime import date, timedelta

import polars as pl

from app.datasets.profiler import profile_frame
from app.datasets.refusal import assess
from app.forecasting.frequency import infer_cadence
from app.models.enums import ForecastFrequency
from app.schema.resolve import propose

START = date(2024, 1, 1)


def _spaced(days: int, count: int = 5) -> list[date]:
    return [START + timedelta(days=days * step) for step in range(count)]


def _frame(periods: list[date]) -> pl.DataFrame:
    return pl.DataFrame(
        {"order_date": [day.isoformat() for day in periods], "revenue": [100.0] * len(periods)}
    )


def test_eight_day_spacing_reads_as_weekly() -> None:
    cadence = infer_cadence(_spaced(8))

    assert cadence.frequency is ForecastFrequency.WEEKLY
    assert cadence.standard is True


def test_nine_day_spacing_never_collapses_into_a_quarter() -> None:
    cadence = infer_cadence(_spaced(9))

    assert cadence.frequency is ForecastFrequency.WEEKLY
    assert cadence.standard is False


def test_dates_that_would_share_a_period_leave_the_frequency_unread() -> None:
    twice_a_week = [
        START + timedelta(days=7 * week + offset) for week in range(20) for offset in (0, 3)
    ]

    assert infer_cadence(twice_a_week).frequency is None


def test_sparse_months_are_read_as_months_with_gaps_rather_than_quarters() -> None:
    every_other_month = [date(2024, month, 1) for month in (1, 3, 5, 7, 9, 11)]

    cadence = infer_cadence(every_other_month)

    assert cadence.frequency is ForecastFrequency.MONTHLY
    assert cadence.standard is False


def test_an_uncertain_cadence_is_flagged_by_the_profile_the_mapping_and_the_intake() -> None:
    frame = _frame(_spaced(9, 12))

    profile = profile_frame(frame)
    proposal, _ = propose(frame)
    verdict = assess(profile, frame=frame)

    assert profile.detected_frequency is ForecastFrequency.WEEKLY
    assert profile.frequency_uncertain is True
    assert any("not spaced an hour, a day, a week" in warning for warning in profile.warnings)
    assert "frequency_from_calendar" in [warning.code for warning in proposal.warnings]
    assert proposal.needs_confirmation is True
    assert "uncertain_spacing" in [question.code for question in verdict.questions]


def test_a_standard_cadence_is_not_questioned() -> None:
    frame = _frame(_spaced(7, 12))

    profile = profile_frame(frame)
    proposal, _ = propose(frame)

    assert profile.frequency_uncertain is False
    assert "frequency_from_calendar" not in [warning.code for warning in proposal.warnings]
