from __future__ import annotations

import json
import logging
import uuid
from datetime import date
from types import SimpleNamespace

from app.core.budget import RunTimings, Stage
from app.core.logging import _ContextFilter, _JsonFormatter, log_context
from app.forecasting.engine import ForecastInput, SeriesInput
from app.models.enums import ForecastFrequency, ModelKind
from app.services import run_log


def _run(**overrides):
    values = {
        "dataset_id": uuid.uuid4(),
        "frequency": ForecastFrequency.MONTHLY,
        "horizon": 6,
        "target_column": "Net Sales",
        "group_by": ["Region"],
        "attempt": 1,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _candidate(
    model: str, *, failed: bool = False, folds_failed: int = 0, folds_planned: int = 5, reason=None
):
    return {
        "model": model,
        "failed": failed,
        "failure_reason": reason,
        "folds_failed": folds_failed,
        "folds_planned": folds_planned,
        "stopped_by_budget": False,
    }


def _output(candidates, *, fallback: bool = False):
    timings = RunTimings()
    timings.record(Stage.FIT, 2.0)
    timings.record(Stage.FIT, 1.5)
    timings.record(Stage.PREDICT, 0.25)
    return SimpleNamespace(
        selected_model=ModelKind.THETA,
        used_fallback=fallback,
        fallback_reason="every candidate failed" if fallback else None,
        candidates=candidates,
        timings=timings,
    )


def test_the_start_line_describes_the_data_the_run_works_on() -> None:
    payload = ForecastInput(
        series=SeriesInput(
            periods=[date(2025, 1, 1), date(2025, 2, 1), date(2025, 3, 1)], values=[1, 2, 3]
        ),
        frequency=ForecastFrequency.MONTHLY,
        horizon=6,
        drivers={"price": [1.0, 2.0, 3.0]},
    )

    fields = run_log.started_fields(_run(), payload)

    assert fields["history_periods"] == 3
    assert fields["history_start"] == "2025-01-01"
    assert fields["history_end"] == "2025-03-01"
    assert fields["group_by"] == ["Region"]
    assert fields["drivers"] == 1
    assert fields["frequency"] == "monthly"


def test_each_failed_candidate_is_logged_with_its_reason(caplog) -> None:
    output = _output(
        [
            _candidate("theta"),
            _candidate("prophet", failed=True, folds_failed=5, reason="ValueError: bad data"),
            _candidate("sarimax", folds_failed=2, reason="did not converge"),
        ]
    )

    with caplog.at_level(logging.INFO, logger="app.forecast_runs"):
        run_log.log_model_search(output, 12.34)

    failed = [record for record in caplog.records if record.levelno == logging.WARNING]
    assert len(failed) == 1
    assert "prophet failed: ValueError: bad data (5 of 5 folds failed)" in failed[0].getMessage()
    assert any("sarimax lost folds" in record.getMessage() for record in caplog.records)
    summary = caplog.records[-1]
    assert summary.getMessage() == "Model search picked theta from 3 candidates (1 failed) in 12.3s"
    assert summary.candidates_failed == ["prophet"]
    assert summary.stage_seconds == {"fit": 3.5, "predict": 0.25}


def test_a_model_that_is_not_installed_is_noted_not_warned(caplog) -> None:
    output = _output(
        [
            _candidate("theta"),
            _candidate("prophet", failed=True, folds_planned=0, reason="Prophet is not installed."),
        ]
    )

    with caplog.at_level(logging.INFO, logger="app.forecast_runs"):
        run_log.log_model_search(output, 5.8)

    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]
    assert (
        caplog.records[0].getMessage()
        == "Candidate prophet was not tried: Prophet is not installed."
    )
    summary = caplog.records[-1]
    assert summary.getMessage() == (
        "Model search picked theta from 1 candidates (0 failed, 1 not available) in 5.8s"
    )
    assert summary.candidates_failed == []
    assert summary.candidates_skipped == ["prophet"]


def test_a_fallback_is_a_warning(caplog) -> None:
    with caplog.at_level(logging.INFO, logger="app.forecast_runs"):
        run_log.log_model_search(_output([_candidate("theta")], fallback=True), 1.0)

    assert caplog.records[-1].levelno == logging.WARNING
    assert "fell back to theta" in caplog.records[-1].getMessage()


def test_a_long_reason_is_cut_short() -> None:
    reason = "x" * 1000
    assert len(run_log._shorten(reason)) == run_log.MAX_LOGGED_REASON
    assert run_log._shorten(None) == "no reason recorded"


def test_a_failed_run_says_where_it_stopped(caplog) -> None:
    with caplog.at_level(logging.INFO, logger="app.forecast_runs"):
        run_log.log_finished("failed", 40.0, "backtesting", "Out of memory")

    record = caplog.records[-1]
    assert record.levelno == logging.WARNING
    assert record.getMessage() == (
        "Forecast run ended as failed at stage backtesting after 40.0s: Out of memory"
    )


def test_json_lines_carry_the_run_and_its_workspace() -> None:
    run_id, workspace_id = uuid.uuid4(), uuid.uuid4()
    record = logging.LogRecord("app.forecast_runs", logging.INFO, __file__, 1, "done", None, None)
    record.event = "forecast_run_finished"

    with log_context(run_id=run_id, workspace_id=workspace_id):
        _ContextFilter().filter(record)

    line = json.loads(_JsonFormatter().format(record))
    assert line["run_id"] == str(run_id)
    assert line["workspace_id"] == str(workspace_id)
    assert line["event"] == "forecast_run_finished"
