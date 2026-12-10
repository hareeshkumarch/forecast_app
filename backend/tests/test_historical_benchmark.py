from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pytest

from app.forecasting.frequency import add_periods
from app.models.enums import ForecastFrequency
from benchmarks import historical
from benchmarks.historical import INCUMBENT, Corpus, Forecast, Method, Series

MONTHLY = ForecastFrequency.MONTHLY
HORIZON = 3
LENGTH = 40


def _months(count: int) -> tuple[date, ...]:
    return tuple(add_periods(date(2020, 1, 1), step, MONTHLY) for step in range(count))


def _corpus() -> Corpus:
    t = np.arange(LENGTH, dtype=float)
    smooth = 100 + 2 * t + 10 * np.sin(2 * np.pi * t / 12)
    lumpy = np.zeros(LENGTH)
    lumpy[::4] = [5, 40, 2, 60, 1, 35, 3, 70, 4, 50]
    return Corpus(
        name="tiny",
        note="two series",
        series=(
            Series("shop/smooth", MONTHLY, _months(LENGTH), tuple(smooth.tolist())),
            Series("shop/lumpy", MONTHLY, _months(LENGTH), tuple(lumpy.tolist())),
        ),
    )


def _fast_methods() -> list[Method]:
    return [
        Method(INCUMBENT, candidate_models=("naive", "seasonal_naive")),
        Method("naive", candidate_models=("naive",)),
        Method("last_value", baseline="last_value"),
        Method("seasonal_repeat", baseline="seasonal_repeat"),
    ]


def test_rolling_cutoffs_stop_short_of_the_outer_holdout() -> None:
    series = _corpus().series[0]

    cutoffs = historical.cutoffs_for(series, HORIZON, origins=3)

    assert [cutoff.observations for cutoff in cutoffs] == [28, 31, 34, 37]
    assert [cutoff.holdout for cutoff in cutoffs] == [False, False, False, True]
    assert all(cutoff.observations + HORIZON <= 37 for cutoff in cutoffs[:-1])
    assert cutoffs[-1].train_through == series.periods[36]
    assert historical.cutoffs_for(series, HORIZON, origins=3) == cutoffs


def test_cutoffs_need_enough_history_to_train_on() -> None:
    short = Series("short", MONTHLY, _months(10), tuple(float(v) for v in range(10)))

    assert historical.cutoffs_for(short, HORIZON, origins=3) == []
    assert [c.observations for c in historical.cutoffs_for(short, 2, origins=3)] == [8]


def test_the_baselines_repeat_the_last_value_and_the_last_season() -> None:
    train = np.arange(1.0, 9.0)

    assert historical.last_value(train, 3).tolist() == [8.0, 8.0, 8.0]
    assert historical.seasonal_repeat(train, 6, 4).tolist() == [5.0, 6.0, 7.0, 8.0, 5.0, 6.0]
    assert historical.seasonal_repeat(train[:3], 2, 4) is None


def test_a_summary_counts_what_could_not_be_evaluated_and_skips_wmape_for_lumpy_demand() -> None:
    actual = np.asarray([10.0, 20.0])
    forecasts = [
        Forecast("m", "a", "smooth", True, actual, 5.0, predicted=np.asarray([12.0, 18.0])),
        Forecast("m", "b", "smooth", True, actual, 5.0),
        Forecast("m", "c", "lumpy", True, actual, 5.0, predicted=np.asarray([10.0, 30.0])),
    ]

    overall = historical.summarise(forecasts, "m")
    assert (overall.planned, overall.evaluated) == (6, 4)
    assert overall.evaluation_coverage_pct == pytest.approx(66.6667, abs=1e-3)
    assert overall.bias_pct == pytest.approx(10 / 60 * 100)
    assert overall.scaled_error == pytest.approx((2 + 2 + 0 + 10) / 4 / 5)
    assert overall.wmape_pct == pytest.approx(4 / 30 * 100), "wMAPE leaves the lumpy series out"

    lumpy = historical.summarise(forecasts, "m", demand="lumpy")
    assert lumpy.wmape_pct is None and lumpy.scaled_error == pytest.approx(1.0)

    second = historical.summarise(forecasts, "m", step=2)
    assert (second.planned, second.evaluated) == (3, 2)
    assert second.bias_pct == pytest.approx((-2 + 10) / 40 * 100)


def test_the_benchmark_scores_every_method_at_the_same_cutoffs() -> None:
    corpus = _corpus()

    evaluation = historical.evaluate(
        corpus, methods=_fast_methods(), origins=2, horizon=HORIZON, max_folds=1
    )
    result = historical.report(evaluation, horizon=HORIZON, max_folds=1)

    assert result["protocol"] == historical.PROTOCOL
    assert result["corpus"]["digest"] == corpus.digest
    assert result["demand"] == {"shop/lumpy": "lumpy", "shop/smooth": "smooth"}
    assert len(result["cutoffs"]) == 6
    assert sum(cutoff["holdout"] for cutoff in result["cutoffs"]) == 2

    for name in ("rolling", "holdout"):
        block = result[name]
        overall = {row["method"]: row for row in block["overall"]}
        assert set(overall) == {INCUMBENT, "naive", "last_value", "seasonal_repeat"}
        planned = {row["planned"] for row in overall.values()}
        assert planned == {(4 if name == "rolling" else 2) * HORIZON}, "same forecast dates"
        assert all(row["evaluation_coverage_pct"] == 100.0 for row in overall.values())
        assert overall[INCUMBENT]["fit_seconds"] is not None
        assert overall["last_value"]["fit_seconds"] is None
        assert overall[INCUMBENT]["interval_coverage_pct"] is not None
        steps = {row["step"] for row in block["by_horizon"]}
        assert steps == {1, 2, 3}
        lumpy = [row for row in block["by_demand"] if row["demand"] == "lumpy"]
        assert lumpy and all(row["wmape_pct"] is None for row in lumpy)

    assert result["verdict"]["best_baseline"] in historical.BASELINES
    text = historical.render(result)
    assert "OUTER HOLDOUT" in text and "by demand type" in text


def test_reports_compare_only_on_the_same_data_and_protocol() -> None:
    corpus = _corpus()
    methods = _fast_methods()[2:]
    first = historical.report(
        historical.evaluate(corpus, methods=methods, origins=1, horizon=HORIZON),
        horizon=HORIZON,
        max_folds=3,
    )

    assert any("last_value" in line for line in historical.compare(first, first))

    other = Corpus("tiny", "changed", (corpus.series[0],))
    second = historical.report(
        historical.evaluate(other, methods=methods, origins=1, horizon=HORIZON),
        horizon=HORIZON,
        max_folds=3,
    )
    with pytest.raises(SystemExit, match="other data"):
        historical.compare(second, first)


def test_your_own_history_becomes_one_series_per_key_with_gaps_as_zero(tmp_path: Path) -> None:
    source = tmp_path / "orders.csv"
    source.write_text(
        "order_date,region,revenue\n"
        "2024-01-05,North,10\n2024-01-20,North,5\n2024-03-02,North,7\n"
        "2024-01-09,South,3\n2024-02-11,South,4\n",
        encoding="utf-8",
    )

    corpus = historical.file_corpus(
        source,
        time_column="order_date",
        value_column="revenue",
        series_columns=["region"],
        frequency=MONTHLY,
    )

    north, south = corpus.series
    assert north.key == "North" and north.values == (15.0, 0.0, 7.0)
    assert north.periods == (date(2024, 1, 1), date(2024, 2, 1), date(2024, 3, 1))
    assert south.values == (3.0, 4.0)


def test_the_public_corpus_is_recorded_history() -> None:
    corpus = historical.public_corpus()

    keys = [series.key for series in corpus.series]
    assert len(keys) == 10 and "us-macro/realgdp" in keys and "mauna-loa/co2" in keys
    gdp = corpus.series[keys.index("us-macro/realgdp")]
    assert gdp.periods[0] == date(1959, 1, 1) and gdp.values[0] == pytest.approx(2710.349)
    assert corpus.digest == historical.public_corpus().digest
