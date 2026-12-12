from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from app.models.enums import ForecastFrequency

SEASONAL_PERIODS: dict[ForecastFrequency, int] = {
    ForecastFrequency.HOURLY: 24,
    ForecastFrequency.DAILY: 7,
    ForecastFrequency.WEEKLY: 52,
    ForecastFrequency.MONTHLY: 12,
    ForecastFrequency.QUARTERLY: 4,
    ForecastFrequency.YEARLY: 1,
}

SEASONAL_CANDIDATES: dict[ForecastFrequency, tuple[int, ...]] = {
    ForecastFrequency.HOURLY: (24, 168),
    ForecastFrequency.DAILY: (7, 14, 30, 91, 365),
    ForecastFrequency.WEEKLY: (4, 13, 26, 52),
    ForecastFrequency.MONTHLY: (3, 4, 6, 12),
    ForecastFrequency.QUARTERLY: (4,),
    ForecastFrequency.YEARLY: (),
}

APPROX_DAYS: dict[ForecastFrequency, float] = {
    ForecastFrequency.HOURLY: 1 / 24,
    ForecastFrequency.DAILY: 1.0,
    ForecastFrequency.WEEKLY: 7.0,
    ForecastFrequency.MONTHLY: 30.44,
    ForecastFrequency.QUARTERLY: 91.31,
    ForecastFrequency.YEARLY: 365.25,
}

MIN_OBSERVATIONS: dict[ForecastFrequency, int] = {
    ForecastFrequency.HOURLY: 48,
    ForecastFrequency.DAILY: 14,
    ForecastFrequency.WEEKLY: 12,
    ForecastFrequency.MONTHLY: 8,
    ForecastFrequency.QUARTERLY: 6,
    ForecastFrequency.YEARLY: 5,
}

HORIZON_LIMITS: dict[ForecastFrequency, int] = {
    ForecastFrequency.HOURLY: 720,
    ForecastFrequency.DAILY: 365,
    ForecastFrequency.WEEKLY: 365,
    ForecastFrequency.MONTHLY: 365,
    ForecastFrequency.QUARTERLY: 365,
    ForecastFrequency.YEARLY: 365,
}

LONGEST_HORIZON = max(HORIZON_LIMITS.values())


def horizon_limit(frequency: ForecastFrequency) -> int:
    return HORIZON_LIMITS[frequency]


def seasonal_period(frequency: ForecastFrequency) -> int:
    return SEASONAL_PERIODS[frequency]


def periods_per_year(frequency: ForecastFrequency) -> int:
    return max(1, round(365.25 / APPROX_DAYS[frequency]))


def comparison_window(frequency: ForecastFrequency, n_observations: int) -> int:
    year = periods_per_year(frequency)
    if n_observations >= 2 * year:
        return year
    return max(1, n_observations // 2)


def candidate_periods(frequency: ForecastFrequency, n_observations: int) -> list[int]:
    return [
        period
        for period in SEASONAL_CANDIDATES[frequency]
        if period >= 2 and n_observations >= 2 * period + 1
    ]


def min_observations(frequency: ForecastFrequency) -> int:
    return MIN_OBSERVATIONS[frequency]


MONTHS_PER_PERIOD: dict[ForecastFrequency, int] = {
    ForecastFrequency.QUARTERLY: 3,
    ForecastFrequency.YEARLY: 12,
}


def as_moment(value: date) -> datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    return datetime.combine(value, time())


def last_hour(value: date) -> datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    return datetime.combine(value, time(23))


def parse_period(text: str) -> date:
    return datetime.fromisoformat(text) if len(text) > 10 else date.fromisoformat(text)


def as_day(value: date) -> date:
    return value.date() if isinstance(value, datetime) else value


def add_periods(anchor: date, count: int, frequency: ForecastFrequency) -> date:
    if frequency is ForecastFrequency.HOURLY:
        return as_moment(anchor) + timedelta(hours=count)
    anchor = as_day(anchor)
    if frequency is ForecastFrequency.DAILY:
        return anchor + timedelta(days=count)
    if frequency is ForecastFrequency.WEEKLY:
        return anchor + timedelta(weeks=count)

    months = count * MONTHS_PER_PERIOD.get(frequency, 1)
    total = (anchor.year * 12 + anchor.month - 1) + months
    year, month = divmod(total, 12)
    month += 1

    if month == 12:
        last_day = 31
    else:
        last_day = (date(year + (month // 12), (month % 12) + 1, 1) - timedelta(days=1)).day
    return date(year, month, min(anchor.day, last_day))


def future_periods(last_period: date, horizon: int, frequency: ForecastFrequency) -> list[date]:
    return [add_periods(last_period, step, frequency) for step in range(1, horizon + 1)]


def period_start(day: date, frequency: ForecastFrequency) -> date:
    if frequency is ForecastFrequency.HOURLY:
        return as_moment(day).replace(minute=0, second=0, microsecond=0)
    day = as_day(day)
    if frequency is ForecastFrequency.DAILY:
        return day
    if frequency is ForecastFrequency.WEEKLY:
        return day - timedelta(days=day.weekday())
    if frequency is ForecastFrequency.QUARTERLY:
        return date(day.year, 3 * ((day.month - 1) // 3) + 1, 1)
    if frequency is ForecastFrequency.YEARLY:
        return date(day.year, 1, 1)
    return date(day.year, day.month, 1)


def period_end(period: date, frequency: ForecastFrequency) -> date:
    if frequency is ForecastFrequency.HOURLY:
        return period_start(period, frequency)
    return add_periods(period_start(period, frequency), 1, frequency) - timedelta(days=1)


def period_is_settled(period: date, covered_through: date, frequency: ForecastFrequency) -> bool:
    if frequency is ForecastFrequency.HOURLY:
        return period_start(period, frequency) <= period_start(covered_through, frequency)
    if period_end(period, frequency) <= covered_through:
        return True
    return period_start(period, frequency) < period_start(covered_through, frequency)


HOURLY_GAP_SECONDS = 3600

FREQUENCY_BANDS: tuple[tuple[ForecastFrequency, int, int], ...] = (
    (ForecastFrequency.DAILY, 1, 1),
    (ForecastFrequency.WEEKLY, 6, 8),
    (ForecastFrequency.MONTHLY, 27, 32),
    (ForecastFrequency.QUARTERLY, 88, 93),
    (ForecastFrequency.YEARLY, 360, 370),
)

MIN_GRID_COVERAGE = 0.3

MIN_GAP_AGREEMENT = 0.5


def _in_band(gap: int, low: int, high: int) -> bool:
    return low <= gap <= high


@dataclass(frozen=True, slots=True)
class Cadence:
    frequency: ForecastFrequency | None
    standard: bool = False


def _hourly(periods: list[date]) -> bool:
    moments = sorted({as_moment(value) for value in periods if isinstance(value, datetime)})
    if len(moments) < 3 or all(moment.time() == time() for moment in moments):
        return False
    gaps = sorted((moments[i + 1] - moments[i]).total_seconds() for i in range(len(moments) - 1))
    agreeing = sum(1 for gap in gaps if gap == HOURLY_GAP_SECONDS)
    if agreeing < MIN_GAP_AGREEMENT * len(gaps):
        return False
    span_hours = (moments[-1] - moments[0]).total_seconds() / HOURLY_GAP_SECONDS
    return len(moments) >= MIN_GRID_COVERAGE * (span_hours + 1)


def infer_cadence(periods: list[date]) -> Cadence:
    if len(periods) < 3:
        return Cadence(None)

    if _hourly(periods):
        return Cadence(ForecastFrequency.HOURLY, standard=True)

    ordered = sorted({as_day(value) for value in periods})
    if len(ordered) < 3:
        return Cadence(None)

    gaps = sorted((ordered[i + 1] - ordered[i]).days for i in range(len(ordered) - 1))
    median_gap = gaps[len(gaps) // 2]
    if median_gap <= 0:
        return Cadence(None)

    span_days = (ordered[-1] - ordered[0]).days or 1

    for frequency, low, high in FREQUENCY_BANDS:
        if not _in_band(median_gap, low, high):
            continue

        agreeing = sum(1 for gap in gaps if _in_band(gap, low, high))
        if agreeing < MIN_GAP_AGREEMENT * len(gaps):
            continue

        expected = max(1, round(span_days / APPROX_DAYS[frequency]) + 1)
        if len(ordered) >= MIN_GRID_COVERAGE * expected:
            return Cadence(frequency, standard=True)

    for frequency, _low, _high in FREQUENCY_BANDS:
        expected = max(1, round(span_days / APPROX_DAYS[frequency]) + 1)
        if len(ordered) < MIN_GRID_COVERAGE * expected:
            continue
        separate = len({period_start(day, frequency) for day in ordered}) == len(ordered)
        return Cadence(frequency if separate else None)

    return Cadence(None)
