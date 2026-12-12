from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings

ENV_EXAMPLE = Path(__file__).resolve().parents[2] / ".env.example"

NOT_SETTINGS = {
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "POSTGRES_DB",
    "POSTGRES_PORT",
    "BACKEND_PORT",
    "FRONTEND_PORT",
    "NEXT_PUBLIC_API_BASE_URL",
    "NEXT_PUBLIC_SITE_URL",
    "REDIS_PORT",
    "WORKER_CONCURRENCY",
    "RUN_SEED_ON_STARTUP",
}


def _documented_variables() -> set[str]:
    pattern = re.compile(r"^([A-Z][A-Z0-9_]*)=", re.MULTILINE)
    return set(pattern.findall(ENV_EXAMPLE.read_text()))


def _setting_names() -> set[str]:
    names = set()
    for name, field in Settings.model_fields.items():
        names.add(name.upper())
        if field.alias:
            names.add(field.alias.upper())
    return names


def test_every_documented_variable_still_maps_to_a_setting() -> None:
    documented = _documented_variables() - NOT_SETTINGS
    orphaned = sorted(documented - _setting_names())

    assert not orphaned, f".env.example documents variables Settings no longer has: {orphaned}"


def test_the_forecasting_knobs_are_all_documented() -> None:
    decisive = {
        "FORECAST_MAX_FOLDS",
        "METRIC_WEIGHT_WMAPE",
        "METRIC_WEIGHT_MASE",
        "METRIC_WEIGHT_RMSE",
        "INTERVAL_WEIGHT",
        "SCENARIO_CONFIDENCE",
        "DIVERGENCE_SIGMAS",
        "TUNING_MAX_EVALUATIONS",
        "TUNING_MIN_VALIDATION_ROWS",
        "ENSEMBLE_MAX_MEMBERS",
        "ENSEMBLE_MIN_IMPROVEMENT",
        "MIN_GBM_ROWS",
        "API_MAX_PAGE_SIZE",
        "DRIFT_TRACKING_SIGNAL_LIMIT",
        "DRIFT_WMAPE_LIMIT",
    }
    missing = sorted(decisive - _documented_variables())

    assert not missing, f"settings that change a forecast but are undocumented: {missing}"


def test_metric_weights_that_rank_nothing_are_refused() -> None:
    with pytest.raises(ValidationError, match="cannot all be zero"):
        Settings(
            metric_weight_wmape=0.0,
            metric_weight_mase=0.0,
            metric_weight_rmse=0.0,
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("scenario_confidence", 1.0),
        ("scenario_confidence", 0.0),
        ("interval_weight", -0.1),
        ("metric_weight_wmape", 1.5),
        ("forecast_max_folds", 0),
        ("forecast_model_concurrency", 0),
        ("ensemble_max_members", 1),
        ("ensemble_min_improvement", 1.0),
        ("divergence_sigmas", 0.0),
        ("min_gbm_rows", 1),
        ("api_max_page_size", 0),
        ("tuning_min_validation_rows", 1),
        ("llm_temperature", 2.5),
        ("insight_accuracy_warning", 101.0),
        ("default_horizon_monthly", 0),
        ("drift_tracking_signal_limit", 0.0),
        ("drift_wmape_limit", 101.0),
    ],
)
def test_a_value_outside_its_range_stops_the_boot(field: str, value: float) -> None:
    with pytest.raises(ValidationError):
        Settings(**{field: value})


def test_the_defaults_are_the_ones_the_platform_shipped_with() -> None:
    settings = Settings()

    assert settings.metric_weight_wmape == 0.50
    assert settings.metric_weight_mase == 0.30
    assert settings.metric_weight_rmse == 0.20
    assert settings.interval_weight == 0.15
    assert settings.scenario_confidence == 0.95
    assert settings.divergence_sigmas == 12.0
    assert settings.ensemble_max_members == 4
    assert settings.ensemble_min_improvement == 0.02
    assert settings.tuning_max_evaluations == 24
    assert settings.tuning_min_validation_rows == 6
    assert settings.min_gbm_rows == 8
    assert settings.api_max_page_size == 200
    assert settings.forecast_model_concurrency == 2


def test_the_metric_weights_property_matches_its_fields() -> None:
    settings = Settings(metric_weight_wmape=0.6, metric_weight_mase=0.3, metric_weight_rmse=0.1)

    assert settings.metric_weights == {"wmape": 0.6, "mase": 0.3, "rmse": 0.1}


def test_the_scoring_rule_quotes_the_weights_actually_in_force() -> None:
    from app.forecasting.selection import scoring_rule

    rule = scoring_rule({"wmape": 0.9, "smape": 0.1}, 0.4)

    assert "0.90*norm(wMAPE)" in rule
    assert "0.40*norm(Winkler)" in rule


def test_the_scoring_rule_spells_each_metric_the_way_it_is_written() -> None:
    from app.forecasting.selection import scoring_rule

    assert "norm(wMAPE)" in scoring_rule()
    assert "norm(MASE)" in scoring_rule()
    assert "norm(RMSE)" in scoring_rule()
    assert "norm(sMAPE)" not in scoring_rule()
    assert "norm(sMAPE)" in scoring_rule({"smape": 1.0})
    assert "norm(MAE)" in scoring_rule({"mae": 1.0})


def test_candidate_workers_are_reported_as_shadowed_when_they_are() -> None:
    from app.core.config import settings

    before = (settings.forecast_model_concurrency, settings.forecast_candidate_workers)
    try:
        settings.forecast_model_concurrency = 2
        settings.forecast_candidate_workers = 2
        assert settings.candidate_workers_shadowed

        settings.forecast_model_concurrency = 1
        assert not settings.candidate_workers_shadowed

        settings.forecast_model_concurrency = 2
        settings.forecast_candidate_workers = 1
        assert not settings.candidate_workers_shadowed
    finally:
        settings.forecast_model_concurrency, settings.forecast_candidate_workers = before


def test_the_blas_thread_setting_overrides_a_value_already_in_the_environment() -> None:
    import subprocess
    import sys

    def pinned(env: dict[str, str]) -> str:
        return subprocess.run(
            [sys.executable, "-c", "import app, os; print(os.environ['OPENBLAS_NUM_THREADS'])"],
            capture_output=True,
            text=True,
            check=True,
            cwd=str(Path(__file__).resolve().parents[1]),
            env={**os.environ, **env},
        ).stdout.strip()

    preset = {name: "1" for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS")}

    assert pinned({**preset, "FORECAST_BLAS_THREADS": "4"}) == "4"
    assert pinned({**preset, "FORECAST_BLAS_THREADS": ""}) == "1"
    assert pinned({**preset, "FORECAST_BLAS_THREADS": "not-a-number"}) == "1"


COMPOSE_FILES = (
    Path(__file__).resolve().parents[2] / "docker-compose.yml",
    Path(__file__).resolve().parents[2] / "deploy" / "aws" / "docker-compose.prod.yml",
)


def _env_var_for(name: str) -> str:
    field = Settings.model_fields[name]
    return (field.alias or name).upper()


def _llm_settings() -> set[str]:
    return {
        _env_var_for(name)
        for name in Settings.model_fields
        if name.startswith("llm_") or name == "anthropic_api_key"
    }


class TestTheComposeFilesCarryTheLlmSettings:
    def test_there_are_settings_to_check(self) -> None:
        assert len(_llm_settings()) >= 10

    @pytest.mark.parametrize("compose", COMPOSE_FILES, ids=lambda p: p.name)
    def test_every_one_is_passed_through(self, compose: Path) -> None:
        body = compose.read_text()
        missing = sorted(name for name in _llm_settings() if f"{name}:" not in body)

        assert not missing, f"{compose.name} never passes: {', '.join(missing)}"


def test_no_setting_is_declared_without_being_read() -> None:
    source = "\n".join(
        path.read_text()
        for path in (Path(__file__).resolve().parents[1] / "app").rglob("*.py")
        if path.name != "config.py"
    )
    unread = [
        name
        for name in Settings.model_fields
        if name.startswith(("llm_", "insight_llm")) and f"settings.{name}" not in source
    ]

    assert not unread, f"declared but never read: {', '.join(sorted(unread))}"


def test_the_grouped_series_cap_comes_from_the_environment() -> None:
    import subprocess
    import sys

    script = (
        "from app.datasets import queries; "
        "import uuid; "
        "from app.schemas.forecast import ForecastRunRequest; "
        "print(queries.series_limit(None), queries.series_limit(50_000)); "
        "print(ForecastRunRequest(dataset_id=uuid.uuid4(), max_series=1_800).max_series)"
    )
    shown = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=True,
        cwd=str(Path(__file__).resolve().parents[1]),
        env={**os.environ, "FORECAST_MAX_SERIES": "2000"},
    ).stdout.split()

    assert shown == ["2000", "2000", "1800"]


@pytest.mark.parametrize("compose", COMPOSE_FILES[1:], ids=lambda p: p.name)
def test_the_production_compose_passes_the_series_cap(compose: Path) -> None:
    assert "FORECAST_MAX_SERIES:" in compose.read_text()
