from __future__ import annotations

import logging
from typing import Any

from app.core.logging import get_logger
from app.forecasting.engine import CandidateRow, ForecastInput, ForecastOutput
from app.models.entities import ForecastRun

logger = get_logger("app.forecast_runs")

MAX_LOGGED_REASON = 300


def started_fields(run: ForecastRun, payload: ForecastInput) -> dict[str, Any]:
    periods = payload.series.periods
    return {
        "event": "forecast_run_started",
        "dataset_id": str(run.dataset_id),
        "frequency": str(run.frequency),
        "horizon": run.horizon,
        "history_periods": len(periods),
        "history_start": periods[0].isoformat() if periods else None,
        "history_end": periods[-1].isoformat() if periods else None,
        "target_column": run.target_column,
        "group_by": list(run.group_by or []),
        "segments": len(payload.regions) + len(payload.categories),
        "drivers": len(payload.drivers),
        "attempt": run.attempt,
    }


def log_started(run: ForecastRun, payload: ForecastInput) -> None:
    fields = started_fields(run, payload)
    grouping = f", split by {', '.join(fields['group_by'])}" if fields["group_by"] else ""
    logger.info(
        "Forecast run started on %d %s periods (%s to %s), horizon %d%s",
        fields["history_periods"],
        fields["frequency"],
        fields["history_start"],
        fields["history_end"],
        fields["horizon"],
        grouping,
        extra=fields,
    )


def _was_skipped(row: CandidateRow) -> bool:
    return row["failed"] and row["folds_planned"] == 0


def searched_fields(output: ForecastOutput, seconds: float) -> dict[str, Any]:
    failed = [row["model"] for row in output.candidates if row["failed"] and not _was_skipped(row)]
    skipped = [row["model"] for row in output.candidates if _was_skipped(row)]
    return {
        "event": "forecast_model_search_finished",
        "selected_model": output.selected_model.value,
        "used_fallback": output.used_fallback,
        "candidates": len(output.candidates),
        "candidates_failed": failed,
        "candidates_skipped": skipped,
        "search_seconds": round(seconds, 3),
        "stage_seconds": {
            timing.stage.value: round(output.timings.seconds_in(timing.stage), 3)
            for timing in output.timings.stages
        },
    }


def _shorten(reason: str | None) -> str:
    text = (reason or "no reason recorded").strip()
    return text if len(text) <= MAX_LOGGED_REASON else text[: MAX_LOGGED_REASON - 1] + "…"


def log_model_search(output: ForecastOutput, seconds: float) -> None:
    for row in output.candidates:
        if _was_skipped(row):
            logger.info(
                "Candidate %s was not tried: %s",
                row["model"],
                _shorten(row["failure_reason"]),
                extra={
                    "event": "forecast_candidate_skipped",
                    "model": row["model"],
                    "reason": _shorten(row["failure_reason"]),
                },
            )
            continue
        if not row["failed"] and not row["folds_failed"]:
            continue
        level = logging.WARNING if row["failed"] else logging.INFO
        event = "forecast_candidate_failed" if row["failed"] else "forecast_candidate_folds_failed"
        logger.log(
            level,
            "Candidate %s %s: %s (%d of %d folds failed)",
            row["model"],
            "failed" if row["failed"] else "lost folds",
            _shorten(row["failure_reason"]),
            row["folds_failed"],
            row["folds_planned"],
            extra={
                "event": event,
                "model": row["model"],
                "reason": _shorten(row["failure_reason"]),
                "folds_failed": row["folds_failed"],
                "folds_planned": row["folds_planned"],
                "stopped_by_budget": row["stopped_by_budget"],
            },
        )

    fields = searched_fields(output, seconds)
    if output.used_fallback:
        logger.warning(
            "Model search fell back to %s after %.1fs: %s",
            fields["selected_model"],
            seconds,
            _shorten(output.fallback_reason),
            extra={**fields, "fallback_reason": _shorten(output.fallback_reason)},
        )
        return
    skipped = len(fields["candidates_skipped"])
    logger.info(
        "Model search picked %s from %d candidates (%d failed%s) in %.1fs",
        fields["selected_model"],
        fields["candidates"] - skipped,
        len(fields["candidates_failed"]),
        f", {skipped} not available" if skipped else "",
        seconds,
        extra=fields,
    )


def log_finished(status: str, seconds: float, stage: str | None, error: str | None) -> None:
    fields = {
        "event": "forecast_run_finished",
        "status": status,
        "run_seconds": round(seconds, 3),
        "final_stage": stage,
    }
    if status == "completed":
        logger.info("Forecast run completed in %.1fs", seconds, extra=fields)
        return
    logger.warning(
        "Forecast run ended as %s at stage %s after %.1fs: %s",
        status,
        stage or "unknown",
        seconds,
        _shorten(error),
        extra={**fields, "error": _shorten(error)},
    )
