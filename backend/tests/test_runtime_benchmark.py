from __future__ import annotations

from benchmarks.runtime import MEMBERS_NOTE, _render


def _row(model: str, seconds: float, members_total: bool = False) -> dict[str, object]:
    return {
        "model": model,
        "fit_seconds": seconds,
        "folds": 5,
        "folds_planned": 5,
        "folds_failed": 0,
        "folds_unconverged": 0,
        "stopped_by_budget": False,
        "seconds_are_members_total": members_total,
    }


def _report(rows: list[dict[str, object]]) -> dict[str, object]:
    return {
        "configuration": {
            "seed": 1,
            "observations": 1095,
            "horizon": 28,
            "max_folds": 5,
            "candidate_budget_seconds": 60.0,
            "fit_budget_seconds": 180.0,
            "prophet_available": False,
        },
        "hardware": {"cpus": 4, "machine": "x86_64", "stated_class": "test"},
        "selected_model": "ensemble",
        "total_seconds": 30.0,
        "candidates": rows,
    }


def test_the_ensemble_line_says_its_seconds_are_its_members_and_no_other_line_does() -> None:
    lines = _render(
        _report([_row("ensemble", 16.4, members_total=True), _row("gradient_boosting", 17.72)])
    ).splitlines()

    ensemble = next(line for line in lines if line.startswith("ensemble"))
    boosting = next(line for line in lines if line.startswith("gradient_boosting"))
    assert ensemble.endswith(MEMBERS_NOTE)
    assert MEMBERS_NOTE not in boosting
