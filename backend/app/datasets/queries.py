from __future__ import annotations

import math
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from app.core.config import settings
from app.core.errors import ValidationError
from app.forecasting.frequency import as_moment, comparison_window, periods_per_year
from app.forecasting.hierarchy import weighted_means
from app.models.enums import ForecastFrequency, MeasureAggregation

POOLED_LABEL = "Others"
POOLED_KEY = "(others)"

MISSING_KEY = "(none)"

DATE_TRUNC_PART: dict[ForecastFrequency, str] = {
    ForecastFrequency.HOURLY: "hour",
    ForecastFrequency.DAILY: "day",
    ForecastFrequency.WEEKLY: "week",
    ForecastFrequency.MONTHLY: "month",
    ForecastFrequency.QUARTERLY: "quarter",
    ForecastFrequency.YEARLY: "year",
}

assert set(DATE_TRUNC_PART) == set(ForecastFrequency), "every frequency needs a truncation part"

AGGREGATIONS: dict[MeasureAggregation, str] = {
    MeasureAggregation.SUM: "SUM",
    MeasureAggregation.MEAN: "AVG",
    MeasureAggregation.MEDIAN: "MEDIAN",
    MeasureAggregation.LAST: "LAST",
    MeasureAggregation.MIN: "MIN",
    MeasureAggregation.MAX: "MAX",
}

NOT_REPORTED = float("nan")


def _quote(identifier: str) -> str:
    if not identifier or "\x00" in identifier:
        raise ValidationError(f"Invalid column name: {identifier!r}")
    return '"' + identifier.replace('"', '""') + '"'


def _as_period(value: object, frequency: ForecastFrequency) -> date:
    if isinstance(value, datetime):
        if frequency is ForecastFrequency.HOURLY:
            return value.replace(tzinfo=None)
        return value.date()
    if isinstance(value, date):
        return as_moment(value) if frequency is ForecastFrequency.HOURLY else value
    raise ValidationError(f"Expected a date from the time column, got {type(value).__name__}.")


def _stamp(time_sql: str, frequency: ForecastFrequency) -> str:
    kind = "TIMESTAMP" if frequency is ForecastFrequency.HOURLY else "DATE"
    return f"TRY_CAST({time_sql} AS {kind})"


def _until(end: date, frequency: ForecastFrequency) -> tuple[str, date]:
    if frequency is ForecastFrequency.HOURLY and not isinstance(end, datetime):
        return "<", as_moment(end) + timedelta(days=1)
    return "<=", end


@contextmanager
def connect() -> Iterator[duckdb.DuckDBPyConnection]:
    connection = duckdb.connect(database=":memory:")
    try:
        yield connection
    finally:
        connection.close()


@contextmanager
def _using(borrowed: duckdb.DuckDBPyConnection | None) -> Iterator[duckdb.DuckDBPyConnection]:
    if borrowed is not None:
        yield borrowed
        return
    with connect() as opened:
        yield opened


@dataclass(slots=True)
class AggregatedSeries:
    periods: list[date]
    values: list[float]
    weights: list[float] | None = None
    row_counts: list[int] = field(default_factory=list)
    rows_scanned: int = 0
    rows_usable: int = 0
    duplicate_rows: int = 0


def _source(parquet_path: Path) -> str:
    return f"read_parquet('{Path(parquet_path).as_posix()}')"


def aggregate_candidate_drivers(
    parquet_path: Path,
    time_column: str,
    columns: list[str],
    frequency: ForecastFrequency,
    periods: list[date],
    *,
    aggregation: MeasureAggregation = MeasureAggregation.SUM,
    per_column: dict[str, MeasureAggregation] | None = None,
) -> dict[str, list[float]]:
    if not columns or not periods:
        return {}

    part = DATE_TRUNC_PART[frequency]
    chosen = per_column or {}
    time_sql = _quote(time_column)
    stamp = _stamp(time_sql, frequency)

    def projection(index: int, name: str) -> str:
        reducer = AGGREGATIONS[chosen.get(name, aggregation)]
        order = f" ORDER BY {stamp}" if reducer == "LAST" else ""
        return f"{reducer}(TRY_CAST({_quote(name)} AS DOUBLE){order}) AS c{index}"

    projections = ", ".join(projection(index, name) for index, name in enumerate(columns))

    sql = f"""
        SELECT date_trunc('{part}', {stamp}) AS period, {projections}
        FROM {_source(parquet_path)}
        WHERE {stamp} IS NOT NULL
        GROUP BY ALL
        ORDER BY 1
    """

    with connect() as connection:
        rows = connection.execute(sql).fetchall()

    by_period = {_as_period(row[0], frequency): row[1:] for row in rows}

    out: dict[str, list[float]] = {}
    for index, name in enumerate(columns):
        series = [by_period.get(period, (None,) * len(columns))[index] for period in periods]
        present = sum(1 for value in series if value is not None)
        if present < len(periods) // 2:
            continue
        out[name] = [float("nan") if value is None else float(value) for value in series]

    return out


def aggregate_series(
    parquet_path: Path,
    time_column: str,
    target_column: str,
    frequency: ForecastFrequency,
    *,
    weight_column: str | None = None,
    start: date | None = None,
    end: date | None = None,
    aggregation: MeasureAggregation = MeasureAggregation.SUM,
) -> AggregatedSeries:
    part = DATE_TRUNC_PART[frequency]
    reducer = AGGREGATIONS[aggregation]
    time_sql = _quote(time_column)
    stamp = _stamp(time_sql, frequency)
    target_sql = _quote(target_column)

    select_weight = (
        f", SUM(TRY_CAST({_quote(weight_column)} AS DOUBLE)) AS w" if weight_column else ""
    )

    where = [
        f"{stamp} IS NOT NULL",
        f"TRY_CAST({target_sql} AS DOUBLE) IS NOT NULL",
    ]
    params: list[Any] = []
    if start is not None:
        where.append(f"{stamp} >= ?")
        params.append(start)
    if end is not None:
        operator, bound = _until(end, frequency)
        where.append(f"{stamp} {operator} ?")
        params.append(bound)

    order_for_last = f" ORDER BY {stamp}" if reducer == "LAST" else ""

    sql = f"""
        SELECT
            date_trunc('{part}', {stamp}) AS period,
            {reducer}(TRY_CAST({target_sql} AS DOUBLE){order_for_last}) AS value,
            COUNT(*) AS row_count
            {select_weight}
        FROM {_source(parquet_path)}
        WHERE {" AND ".join(where)}
        GROUP BY ALL
        ORDER BY 1
    """

    scan_sql = f"""
        SELECT
            COUNT(*) AS scanned,
            COUNT(*) FILTER (
                WHERE {stamp} IS NOT NULL
                  AND TRY_CAST({target_sql} AS DOUBLE) IS NOT NULL
            ) AS usable
        FROM {_source(parquet_path)}
    """

    with connect() as connection:
        rows = connection.execute(sql, params).fetchall()
        scan = connection.execute(scan_sql).fetchone()

    scanned, usable = scan if scan else (0, 0)

    if not rows:
        raise ValidationError(
            f"No rows remain after parsing '{time_column}' as dates and "
            f"'{target_column}' as numbers. Check the column selection."
        )

    periods = [_as_period(row[0], frequency) for row in rows]
    values = [float(row[1]) for row in rows]
    row_counts = [int(row[2]) for row in rows]
    weights = [float(row[3] or 0.0) for row in rows] if weight_column else None

    return AggregatedSeries(
        periods=periods,
        values=values,
        weights=weights,
        row_counts=row_counts,
        rows_scanned=int(scanned or 0),
        rows_usable=int(usable or 0),
        duplicate_rows=max(sum(row_counts) - len(row_counts), 0),
    )


@dataclass(slots=True)
class SegmentTotals:
    label: str
    current_total: float
    prior_total: float | None
    series: list[float]
    periods: list[date] = field(default_factory=list)
    values: list[float] = field(default_factory=list)
    counts: list[int] = field(default_factory=list)


def aggregate_segments(
    parquet_path: Path,
    time_column: str,
    target_column: str,
    segment_column: str,
    frequency: ForecastFrequency,
    *,
    window_periods: int | None = None,
    max_segments: int = 12,
    start: date | None = None,
    end: date | None = None,
    aggregation: MeasureAggregation = MeasureAggregation.SUM,
) -> list[SegmentTotals]:
    part = DATE_TRUNC_PART[frequency]
    reducer = AGGREGATIONS[aggregation]
    time_sql = _quote(time_column)
    stamp = _stamp(time_sql, frequency)
    target_sql = _quote(target_column)
    segment_sql = _quote(segment_column)
    order_for_last = f" ORDER BY {stamp}" if reducer == "LAST" else ""

    where = [
        f"{stamp} IS NOT NULL",
        f"TRY_CAST({target_sql} AS DOUBLE) IS NOT NULL",
        f"{segment_sql} IS NOT NULL",
    ]
    params: list[Any] = []
    if start is not None:
        where.append(f"{stamp} >= ?")
        params.append(start)
    if end is not None:
        operator, bound = _until(end, frequency)
        where.append(f"{stamp} {operator} ?")
        params.append(bound)

    sql = f"""
        SELECT
            CAST({segment_sql} AS VARCHAR) AS label,
            date_trunc('{part}', {stamp}) AS period,
            {reducer}(TRY_CAST({target_sql} AS DOUBLE){order_for_last}) AS value,
            COUNT(*) AS observations
        FROM {_source(parquet_path)}
        WHERE {" AND ".join(where)}
        GROUP BY ALL
        ORDER BY 1, 2
    """

    with connect() as connection:
        rows = connection.execute(sql, params).fetchall()

    if not rows:
        return []

    by_label: dict[str, list[tuple[date, float]]] = {}
    observations: dict[str, dict[date, int]] = {}
    for label, period, value, count in rows:
        by_label.setdefault(str(label), []).append((_as_period(period, frequency), float(value)))
        observations.setdefault(str(label), {})[_as_period(period, frequency)] = int(count)

    all_periods = sorted({period for series in by_label.values() for period, _ in series})
    window = window_periods or comparison_window(frequency, len(all_periods))
    current_window = set(all_periods[-window:])
    prior_window = set(all_periods[-2 * window : -window])

    totals: list[SegmentTotals] = []
    for label, series in by_label.items():
        current = sum(value for period, value in series if period in current_window)
        prior = sum(value for period, value in series if period in prior_window)

        observed = dict(series)
        values = [float(observed.get(period, NOT_REPORTED)) for period in all_periods]

        totals.append(
            SegmentTotals(
                label=label,
                current_total=current,
                prior_total=prior if prior_window else None,
                series=[value for period, value in series if period in current_window],
                periods=list(all_periods),
                values=values,
                counts=[observations[label].get(period, 0) for period in all_periods],
            )
        )

    totals.sort(key=lambda t: t.current_total, reverse=True)

    if len(totals) > max_segments:
        head, tail = totals[: max_segments - 1], totals[max_segments - 1 :]
        if aggregation is MeasureAggregation.MEAN:
            others = _pooled_mean_segment(tail, all_periods, current_window, prior_window)
        else:
            others = SegmentTotals(
                label=POOLED_LABEL,
                current_total=sum(t.current_total for t in tail),
                prior_total=(
                    sum(t.prior_total or 0.0 for t in tail)
                    if any(t.prior_total is not None for t in tail)
                    else None
                ),
                series=[sum(window) for window in zip(*(t.series for t in tail), strict=False)],
                periods=list(all_periods),
                values=[sum(values) for values in zip(*(t.values for t in tail), strict=True)],
                counts=[sum(counts) for counts in zip(*(t.counts for t in tail), strict=True)],
            )
        totals = [*head, others]

    return totals


def _pooled_mean_segment(
    tail: list[SegmentTotals],
    all_periods: list[date],
    current_window: set[date],
    prior_window: set[date],
) -> SegmentTotals:
    pooled, observations = weighted_means(
        [np.asarray(t.values, dtype=float) for t in tail],
        [np.asarray(t.counts, dtype=float) for t in tail],
    )
    means = [float(value) for value in pooled]
    observed = [
        (period, value)
        for period, value in zip(all_periods, means, strict=True)
        if math.isfinite(value)
    ]
    return SegmentTotals(
        label=POOLED_LABEL,
        current_total=sum(value for period, value in observed if period in current_window),
        prior_total=(
            sum(value for period, value in observed if period in prior_window)
            if prior_window
            else None
        ),
        series=[value for period, value in observed if period in current_window],
        periods=list(all_periods),
        values=means,
        counts=[int(count) for count in observations],
    )


def column_names(
    parquet_path: Path,
    connection: duckdb.DuckDBPyConnection | None = None,
) -> list[str]:
    with _using(connection) as db:
        cursor = db.execute(f"SELECT * FROM {_source(parquet_path)} LIMIT 0")
        return [str(description[0]) for description in cursor.description or []]


def distinct_series_count(
    parquet_path: Path,
    group_columns: list[str],
    connection: duckdb.DuckDBPyConnection | None = None,
) -> int:
    if not group_columns:
        return 1

    keys = ", ".join(
        f"COALESCE(CAST({_quote(column)} AS VARCHAR), '{MISSING_KEY}')" for column in group_columns
    )
    with _using(connection) as db:
        row = db.execute(
            f"SELECT COUNT(*) FROM (SELECT DISTINCT {keys} FROM {_source(parquet_path)})"
        ).fetchone()
    return int(row[0]) if row else 0


@dataclass(slots=True)
class ObservedWindow:
    covered_through: date | None
    totals: dict[date, float]
    by_key: dict[tuple[str, ...], dict[date, float]]


def observed_window(
    parquet_path: Path,
    time_column: str,
    target_column: str,
    frequency: ForecastFrequency,
    *,
    start: date,
    end: date,
    group_columns: list[str] | None = None,
    aggregation: MeasureAggregation = MeasureAggregation.SUM,
    connection: duckdb.DuckDBPyConnection | None = None,
) -> ObservedWindow:
    part = DATE_TRUNC_PART[frequency]
    reducer = AGGREGATIONS[aggregation]
    time_sql = _quote(time_column)
    stamp = _stamp(time_sql, frequency)
    target_sql = _quote(target_column)
    order_for_last = f" ORDER BY {stamp}" if reducer == "LAST" else ""
    operator, bound = _until(end, frequency)

    where = (
        f"{stamp} IS NOT NULL "
        f"AND TRY_CAST({target_sql} AS DOUBLE) IS NOT NULL "
        f"AND {stamp} >= ? AND {stamp} {operator} ?"
    )
    window: list[Any] = [start, bound]

    totals_sql = f"""
        SELECT
            date_trunc('{part}', {stamp}) AS period,
            {reducer}(TRY_CAST({target_sql} AS DOUBLE){order_for_last}) AS value
        FROM {_source(parquet_path)}
        WHERE {where}
        GROUP BY ALL
        ORDER BY 1
    """

    reach_sql = f"""
        SELECT MAX({stamp})
        FROM {_source(parquet_path)}
        WHERE {stamp} IS NOT NULL
    """

    by_key: dict[tuple[str, ...], dict[date, float]] = {}
    with _using(connection) as db:
        totals = {
            _as_period(row[0], frequency): float(row[1] or 0.0)
            for row in db.execute(totals_sql, list(window)).fetchall()
        }
        reach = db.execute(reach_sql).fetchone()

        if group_columns:
            depth = len(group_columns)
            select_keys = ", ".join(
                f"COALESCE(CAST({_quote(column)} AS VARCHAR), '{MISSING_KEY}') AS k{index}"
                for index, column in enumerate(group_columns)
            )
            keyed_sql = f"""
                SELECT
                    {select_keys},
                    date_trunc('{part}', {stamp}) AS period,
                    {reducer}(TRY_CAST({target_sql} AS DOUBLE){order_for_last}) AS value
                FROM {_source(parquet_path)}
                WHERE {where}
                GROUP BY ALL
            """
            for row in db.execute(keyed_sql, list(window)).fetchall():
                key = tuple(str(value) for value in row[:depth])
                by_key.setdefault(key, {})[_as_period(row[depth], frequency)] = float(
                    row[depth + 1] or 0.0
                )

    covered = reach[0] if reach else None
    return ObservedWindow(
        covered_through=_as_period(covered, frequency) if covered is not None else None,
        totals=totals,
        by_key=by_key,
    )


@dataclass(slots=True)
class GroupedSeries:
    key: dict[str, str]
    label: str
    periods: list[date]
    values: list[float]
    current_total: float
    prior_total: float | None
    pooled_from: int = 0
    counts: list[int] = field(default_factory=list)


DEFAULT_MAX_SERIES = settings.forecast_max_series
SERIES_LABEL_SEPARATOR = " · "


def series_limit(requested: int | None) -> int:
    return max(1, min(int(requested or DEFAULT_MAX_SERIES), DEFAULT_MAX_SERIES))


def aggregate_grouped(
    parquet_path: Path,
    time_column: str,
    target_column: str,
    group_columns: list[str],
    frequency: ForecastFrequency,
    *,
    window_periods: int | None = None,
    max_series: int = DEFAULT_MAX_SERIES,
    start: date | None = None,
    end: date | None = None,
    aggregation: MeasureAggregation = MeasureAggregation.SUM,
) -> list[GroupedSeries]:
    if not group_columns:
        raise ValidationError("Grouped aggregation needs at least one grouping column.")

    requested_window = max(1, int(window_periods)) if window_periods else None
    sql, params = grouped_sql(
        parquet_path,
        time_column,
        target_column,
        group_columns,
        frequency,
        window=requested_window,
        max_series=max(1, min(int(max_series), DEFAULT_MAX_SERIES)),
        start=start,
        end=end,
        aggregation=aggregation,
    )
    with connect() as connection:
        columns = connection.execute(sql, params).fetchnumpy()
    return assemble_grouped(columns, group_columns, frequency, requested_window)


def grouped_sql(
    parquet_path: Path,
    time_column: str,
    target_column: str,
    group_columns: list[str],
    frequency: ForecastFrequency,
    *,
    window: int | None,
    max_series: int,
    start: date | None,
    end: date | None,
    aggregation: MeasureAggregation,
) -> tuple[str, list[Any]]:
    part = DATE_TRUNC_PART[frequency]
    reducer = AGGREGATIONS[aggregation]
    time_sql = _quote(time_column)
    stamp = _stamp(time_sql, frequency)
    target_sql = _quote(target_column)
    group_sql = [_quote(column) for column in group_columns]

    where = [
        f"{stamp} IS NOT NULL",
        f"TRY_CAST({target_sql} AS DOUBLE) IS NOT NULL",
    ]
    params: list[Any] = []
    if start is not None:
        where.append(f"{stamp} >= ?")
        params.append(start)
    if end is not None:
        operator, bound = _until(end, frequency)
        where.append(f"{stamp} {operator} ?")
        params.append(bound)

    order_for_last = f" ORDER BY {stamp}" if reducer == "LAST" else ""
    select_keys = ", ".join(
        f"COALESCE(CAST({column} AS VARCHAR), '{MISSING_KEY}') AS k{index}"
        for index, column in enumerate(group_sql)
    )
    group_keys = ", ".join(f"k{index}" for index in range(len(group_sql)))
    qualified_keys = ", ".join(f"values_by_period.k{index}" for index in range(len(group_sql)))
    rank_order = ", ".join(f"k{index}" for index in range(len(group_sql)))
    keep_count = max_series - 1
    pooled_condition = (
        f"ranked_keys.series_total > {max_series} " f"AND ranked_keys.series_rank > {keep_count}"
    )
    bounded_keys = ",\n            ".join(
        f"CASE WHEN {pooled_condition} THEN '{POOLED_KEY}' "
        f"ELSE values_by_period.k{index} END AS k{index}"
        for index in range(len(group_sql))
    )

    combined = (
        "SUM(amount) / SUM(observations)"
        if aggregation is MeasureAggregation.MEAN
        else "SUM(value)"
    )

    if window:
        ranking_window = str(window)
    else:
        year = periods_per_year(frequency)
        ranking_window = (
            f"CASE WHEN periods.period_count >= {2 * year} THEN {year} "
            "ELSE GREATEST(1, CAST(FLOOR(periods.period_count / 2) AS INTEGER)) END"
        )

    sql = f"""
        WITH values_by_period AS (
            SELECT
                {select_keys},
                date_trunc('{part}', {stamp}) AS period,
                {reducer}(TRY_CAST({target_sql} AS DOUBLE){order_for_last}) AS value,
                SUM(TRY_CAST({target_sql} AS DOUBLE)) AS amount,
                COUNT(*) AS observations
            FROM {_source(parquet_path)}
            WHERE {" AND ".join(where)}
            GROUP BY ALL
        ),
        periods AS (
            SELECT
                period,
                ROW_NUMBER() OVER (ORDER BY period DESC) AS recent_rank,
                COUNT(*) OVER () AS period_count
            FROM (SELECT DISTINCT period FROM values_by_period)
        ),
        key_totals AS (
            SELECT
                {qualified_keys},
                SUM(
                    CASE WHEN periods.recent_rank <= {ranking_window}
                         THEN values_by_period.value ELSE 0 END
                ) AS current_total
            FROM values_by_period
            JOIN periods USING (period)
            GROUP BY {qualified_keys}
        ),
        ranked_keys AS (
            SELECT
                *,
                ROW_NUMBER() OVER (ORDER BY current_total DESC, {rank_order}) AS series_rank,
                COUNT(*) OVER () AS series_total
            FROM key_totals
        ),
        bounded AS (
            SELECT
                {bounded_keys},
                values_by_period.period,
                values_by_period.value,
                values_by_period.amount,
                values_by_period.observations,
                ({pooled_condition}) AS pooled,
                CASE WHEN {pooled_condition}
                     THEN ranked_keys.series_total - {keep_count} ELSE 0 END AS pooled_from
            FROM values_by_period
            JOIN ranked_keys USING ({group_keys})
        )
        SELECT
            {group_keys},
            period,
            {combined} AS value,
            pooled,
            MAX(pooled_from) AS pooled_from,
            SUM(observations) AS observations
        FROM bounded
        GROUP BY {group_keys}, period, pooled
        ORDER BY pooled, {group_keys}, period
    """

    return sql, params


def assemble_grouped(
    columns: dict[str, np.ndarray],
    group_columns: list[str],
    frequency: ForecastFrequency,
    window: int | None,
) -> list[GroupedSeries]:
    pooled = columns["pooled"]
    if pooled.size == 0:
        return []

    keys = [columns[f"k{index}"] for index in range(len(group_columns))]
    boundaries = pooled[1:] != pooled[:-1]
    for column in keys:
        boundaries |= column[1:] != column[:-1]
    starts = np.concatenate(([True], boundaries))
    first_rows = np.flatnonzero(starts)
    row_series = np.cumsum(starts) - 1

    stamps, slots = np.unique(columns["period"], return_inverse=True)
    unit = "datetime64[s]" if frequency is ForecastFrequency.HOURLY else "datetime64[D]"
    calendar: list[date] = stamps.astype(unit).tolist()
    value, observations, pooled_from = (
        np.ma.filled(columns[name], 0) for name in ("value", "observations", "pooled_from")
    )

    shape = (first_rows.size, len(calendar))
    reported = np.zeros(shape)
    reported[row_series, slots] = value
    values = np.full(shape, NOT_REPORTED)
    values[row_series, slots] = value
    counts = np.zeros(shape, dtype=np.int64)
    counts[row_series, slots] = observations

    window = window or comparison_window(frequency, len(calendar))
    current_totals = [sum(row) for row in reported[:, -window:].tolist()]
    prior = reported[:, -2 * window : -window]
    prior_totals: list[float | None] = (
        [sum(row) for row in prior.tolist()] if prior.shape[1] else [None] * first_rows.size
    )

    series = [
        GroupedSeries(
            key=dict(zip(group_columns, key, strict=True)),
            label=POOLED_LABEL if is_pooled else SERIES_LABEL_SEPARATOR.join(key),
            periods=list(calendar),
            values=row_values,
            current_total=current_total,
            prior_total=prior_total,
            pooled_from=pooled_count,
            counts=row_counts,
        )
        for key, is_pooled, pooled_count, row_values, row_counts, current_total, prior_total in zip(
            zip(*(column[first_rows].tolist() for column in keys), strict=True),
            pooled[first_rows].tolist(),
            pooled_from[first_rows].tolist(),
            values.tolist(),
            counts.tolist(),
            current_totals,
            prior_totals,
            strict=True,
        )
    ]
    series.sort(key=lambda item: (item.pooled_from > 0, -item.current_total, item.label))
    return series
