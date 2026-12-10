from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from app.forecasting.frequency import add_periods
from app.models.enums import ForecastFrequency
from benchmarks import historical, pooled
from benchmarks.historical import INCUMBENT, Corpus, Forecast, Method, Series
from benchmarks.pooled import History, pooled_forecasts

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
        Forecast(
            "m", "a", "smooth", "dense", True, actual, 5.0, predicted=np.asarray([12.0, 18.0])
        ),
        Forecast("m", "b", "smooth", "short", True, actual, 5.0),
        Forecast(
            "m", "c", "lumpy", "sparse", True, actual, 5.0, predicted=np.asarray([10.0, 30.0])
        ),
    ]

    overall = historical.summarise(forecasts, "m")
    assert (overall.planned, overall.evaluated) == (6, 4)
    assert overall.evaluation_coverage_pct == pytest.approx(66.6667, abs=1e-3)
    assert overall.bias_pct == pytest.approx(10 / 60 * 100)
    assert overall.scaled_error == pytest.approx((2 + 2 + 0 + 10) / 4 / 5)
    assert overall.wmape_pct == pytest.approx(4 / 30 * 100), "wMAPE leaves the lumpy series out"

    lumpy = historical.summarise(forecasts, "m", demand="lumpy")
    assert lumpy.wmape_pct is None and lumpy.scaled_error == pytest.approx(1.0)

    short = historical.summarise(forecasts, "m", history="short")
    assert (short.planned, short.evaluated) == (2, 0)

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
        assert {row["history"] for row in block["by_history"]} == {"dense", "sparse"}

    assert result["history"] == {"shop/lumpy": "sparse", "shop/smooth": "dense"}
    assert result["verdict"]["best_baseline"] in historical.BASELINES
    assert set(result["verdict"]["skill_vs_incumbent"]) == {
        "naive",
        "last_value",
        "seasonal_repeat",
    }
    text = historical.render(result)
    assert "OUTER HOLDOUT" in text and "by demand type" in text and "by history" in text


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


def _related(count: int, length: int, short: int) -> tuple[np.ndarray, Corpus]:
    t = np.arange(length, dtype=float)
    shape = 1 + 0.4 * np.sin(2 * np.pi * t / 12)
    series = [
        Series(
            f"shop/{index}", MONTHLY, _months(length), tuple((10.0 * (index + 1) * shape).tolist())
        )
        for index in range(count)
    ]
    series.append(
        Series(
            "shop/new", MONTHLY, _months(length)[-short:], tuple((25.0 * shape[-short:]).tolist())
        )
    )
    return shape, Corpus("related", "one shared season", tuple(series))


def test_a_series_is_short_below_two_seasons_and_sparse_when_demand_is_intermittent() -> None:
    assert historical.history_class(23, "smooth", MONTHLY) == "short"
    assert historical.history_class(23, "lumpy", MONTHLY) == "short"
    assert historical.history_class(24, "intermittent", MONTHLY) == "sparse"
    assert historical.history_class(24, "erratic", MONTHLY) == "dense"


def test_the_shared_model_borrows_a_season_that_a_short_series_has_not_shown_yet() -> None:
    shape, corpus = _related(count=6, length=60, short=20)
    cut = 48
    histories = [
        History(s.key, s.periods[: len(s.values) - 12], np.asarray(s.values[: len(s.values) - 12]))
        for s in corpus.series
    ]
    assert histories[-1].values.size == 8, "less than one season of its own"

    forecasts = pooled_forecasts(histories, MONTHLY, 12)

    truth = 25.0 * shape[cut:]
    shared = np.mean(np.abs(forecasts["shop/new"] - truth))
    flat = np.mean(np.abs(historical.last_value(histories[-1].values, 12) - truth))
    assert shared < flat / 2
    assert set(forecasts) == {s.key for s in corpus.series}
    assert all(f.shape == (12,) and np.all(f >= 0) for f in forecasts.values())


def test_the_shared_model_needs_enough_rows_to_train() -> None:
    tiny = [History("a", _months(3), np.asarray([1.0, 2.0, 3.0]))]

    assert pooled_forecasts(tiny, MONTHLY, 2) == {}


def test_one_shared_fit_serves_every_series_at_a_cutoff_and_sees_nothing_after_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, corpus = _related(count=3, length=48, short=30)
    seen: list[tuple[date, list[date]]] = []

    def spy(
        histories: Sequence[History], frequency: ForecastFrequency, horizon: int
    ) -> dict[str, np.ndarray]:
        seen.append((max(h.periods[-1] for h in histories), [h.periods[-1] for h in histories]))
        return pooled_forecasts(histories, frequency, horizon)

    monkeypatch.setattr(historical, "pooled_forecasts", spy)
    methods = [Method(pooled.NAME, shared=True), Method("last_value", baseline="last_value")]

    evaluation = historical.evaluate(corpus, methods=methods, origins=2, horizon=HORIZON)
    result = historical.report(evaluation, horizon=HORIZON, max_folds=1)

    through = {cutoff.train_through for cutoff in evaluation.cutoffs}
    assert len(seen) == len(through), "one fit per cutoff date, shared by every series"
    assert {latest for latest, _ in seen} == through
    assert all(all(end <= latest for end in ends) for latest, ends in seen)
    overall = {row["method"]: row for row in result["holdout"]["overall"]}
    assert overall[pooled.NAME]["evaluation_coverage_pct"] == 100.0
    assert overall[pooled.NAME]["fit_seconds"] is not None
    assert result["history"]["shop/new"] == "dense"


def test_the_panel_corpus_mixes_dense_sparse_and_short_history() -> None:
    corpus = historical.panel_corpus()

    kinds = [series.key.split("/")[1].rsplit("-", 1)[0] for series in corpus.series]
    assert (kinds.count("dense"), kinds.count("sparse"), kinds.count("short")) == (12, 8, 8)
    lengths = {len(series.values) for series in corpus.series if "short" in series.key}
    assert lengths and all(24 <= length <= 30 for length in lengths)
    assert all(series.periods[-1] == date(2024, 12, 1) for series in corpus.series)
    assert corpus.digest == historical.panel_corpus().digest
