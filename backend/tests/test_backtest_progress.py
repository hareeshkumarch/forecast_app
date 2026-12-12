from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.forecasting import engine
from app.forecasting.backtest import BacktestResult
from app.models.enums import ModelKind


def _result(kind: ModelKind) -> BacktestResult:
    return BacktestResult(model=kind, confidence_level=0.8, folds_planned=1)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        self.now += 10.0
        return self.now


@pytest.fixture
def budget(monkeypatch):
    monkeypatch.setattr(engine.settings, "forecast_candidate_budget_seconds", 60.0)


def test_a_long_fit_moves_the_bar_before_any_model_finishes(budget) -> None:
    release = threading.Event()
    kinds = [ModelKind.PROPHET, ModelKind.THETA]
    ticks: list[tuple[float, str]] = []
    done: list[int] = []

    def slow(kind: ModelKind) -> BacktestResult:
        release.wait(5)
        return _result(kind)

    def on_tick(fraction: float, line: str) -> None:
        ticks.append((fraction, line))
        if len(ticks) >= 3:
            release.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {pool.submit(slow, kind): index for index, kind in enumerate(kinds)}
        results = engine._collect(
            futures,
            len(kinds),
            2,
            ["prophet", "theta"],
            lambda completed, _index: done.append(completed),
            on_tick,
            clock=FakeClock(),
            tick_seconds=0.01,
        )

    assert [result.model for result in results] == kinds
    assert done == [1, 2]
    fractions = [fraction for fraction, _ in ticks]
    assert fractions[:3] == pytest.approx([0.0, 20 / 60, 40 / 60])
    assert "prophet and theta" in ticks[-1][1]
    assert "0 of 2 candidate models done" in ticks[-1][1]


def test_a_stuck_fit_never_counts_as_finished(budget) -> None:
    assert engine._in_flight_share(10_000.0, 60.0) == engine.IN_FLIGHT_SHARE
    assert engine._in_flight_share(30.0, 60.0) == pytest.approx(0.5)
    assert engine._in_flight_share(-1.0, 60.0) == 0.0
    assert engine._in_flight_share(5.0, 0.0) == 0.0


def test_the_ticking_line_says_what_is_left_to_start() -> None:
    line = engine._ticking_line({"prophet": 42.4, "sarimax": 12.0}, 3, 8)

    assert line.startswith("Fitting prophet and sarimax, 42s so far")
    assert "3 of 8 candidate models done; 3 still to start" in line


def test_only_as_many_fits_as_lanes_are_counted_as_running(budget) -> None:
    gate = threading.Event()
    ticks: list[tuple[float, str]] = []

    def wait_for_gate(kind: ModelKind) -> BacktestResult:
        gate.wait(5)
        return _result(kind)

    def on_tick(fraction: float, line: str) -> None:
        ticks.append((fraction, line))
        if len(ticks) >= 2:
            gate.set()

    kinds = [ModelKind.ETS, ModelKind.THETA, ModelKind.NAIVE]
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(wait_for_gate, kind): index for index, kind in enumerate(kinds)}
        engine._collect(
            futures,
            len(kinds),
            1,
            ["ets", "theta", "naive"],
            lambda *_: None,
            on_tick,
            clock=FakeClock(),
            tick_seconds=0.01,
        )

    assert ticks
    assert all(fraction <= engine.IN_FLIGHT_SHARE for fraction, _ in ticks)
    assert "Fitting ets," in ticks[0][1]
