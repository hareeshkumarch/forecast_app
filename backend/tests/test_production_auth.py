from __future__ import annotations

import re
import time
import uuid
from pathlib import Path

import jwt
import pytest
from pydantic import ValidationError

import app.core.config as config
from app.core.config import settings
from app.models.entities import AppUser
from app.models.enums import AccessRole, AccessStatus

SECRET = "production-auth-test-secret"
DEPLOY = Path(__file__).resolve().parents[2] / "deploy" / "aws"


def _production(**overrides) -> config.Settings:
    values = {
        "APP_ENV": "production",
        "credential_secret_key": "x" * 40,
        "database_fallback_enabled": False,
        "cors_origins_raw": "https://example.com",
        "auth_enabled": True,
        "auth_require_approval": True,
        "supabase_url": "https://abcdefgh.supabase.co",
    }
    values.update(overrides)
    return config.Settings(**values)


def test_a_complete_production_configuration_starts() -> None:
    built = _production()

    assert built.auth_enabled
    assert built.supabase_jwks_url.startswith("https://abcdefgh.supabase.co/")


def test_a_signing_secret_alone_is_enough_to_verify_tokens() -> None:
    _production(supabase_url="", supabase_jwt_secret="s" * 32)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"auth_enabled": False}, "AUTH_ENABLED"),
        ({"auth_require_approval": False}, "AUTH_REQUIRE_APPROVAL"),
        ({"supabase_url": ""}, "verify sign-in tokens"),
        ({"supabase_url": "https://example.com"}, "verify sign-in tokens"),
    ],
)
def test_production_refuses_to_start_without_enforced_sign_in(overrides, message) -> None:
    with pytest.raises(ValidationError, match=message):
        _production(**overrides)


def test_development_may_still_run_without_sign_in() -> None:
    built = config.Settings(APP_ENV="development", auth_enabled=False)

    assert not built.auth_enabled


def _assignments(path: Path) -> dict[str, str]:
    pattern = re.compile(r"^([A-Z][A-Z0-9_]*)=(.*)$", re.MULTILINE)
    return {name: value.strip() for name, value in pattern.findall(path.read_text())}


def test_the_production_example_turns_on_what_production_requires() -> None:
    example = _assignments(DEPLOY / "env.production.example")

    assert example["AUTH_ENABLED"] == "true"
    assert example["AUTH_REQUIRE_APPROVAL"] == "true"
    assert "SUPABASE_URL" in example


def test_the_production_compose_file_defaults_sign_in_on() -> None:
    body = (DEPLOY / "docker-compose.prod.yml").read_text()

    assert "AUTH_ENABLED: ${AUTH_ENABLED:-true}" in body
    assert "AUTH_REQUIRE_APPROVAL: ${AUTH_REQUIRE_APPROVAL:-true}" in body


def test_the_rollout_script_checks_that_anonymous_requests_are_refused() -> None:
    body = (DEPLOY / "update-backend.sh").read_text()

    assert '"auth_enabled":true' in body
    assert '"401"' in body


@pytest.fixture
def _sign_in_enforced():
    original = (
        settings.auth_enabled,
        settings.auth_require_approval,
        settings.supabase_jwt_secret,
        settings.auth_admin_emails_raw,
        settings.auth_allowed_email_domains_raw,
        settings.auth_allowlist_raw,
    )
    settings.auth_enabled = True
    settings.auth_require_approval = True
    settings.supabase_jwt_secret = SECRET
    settings.auth_admin_emails_raw = ""
    settings.auth_allowed_email_domains_raw = ""
    settings.auth_allowlist_raw = ""
    yield
    (
        settings.auth_enabled,
        settings.auth_require_approval,
        settings.supabase_jwt_secret,
        settings.auth_admin_emails_raw,
        settings.auth_allowed_email_domains_raw,
        settings.auth_allowlist_raw,
    ) = original


def _bearer(subject: str, email: str) -> dict[str, str]:
    token = jwt.encode(
        {
            "sub": subject,
            "email": email,
            "email_verified": True,
            "aud": "authenticated",
            "exp": int(time.time()) + 600,
        },
        SECRET,
        algorithm="HS256",
    )
    return {"Authorization": f"Bearer {token}"}


_SOMEONE = "00000000-0000-4000-8000-000000000031"

PROTECTED = [
    ("GET", "/api/forecasts"),
    ("POST", "/api/forecasts/run"),
    ("DELETE", f"/api/forecasts/{_SOMEONE}"),
    ("GET", "/api/datasets"),
    ("POST", "/api/datasets/upload"),
    ("DELETE", f"/api/datasets/{_SOMEONE}"),
    ("GET", "/api/connectors"),
    ("POST", "/api/connectors"),
    ("POST", "/api/connectors/test"),
    ("GET", f"/api/exports/{_SOMEONE}"),
    ("GET", f"/api/reports/combined?batch_id={_SOMEONE}"),
]


@pytest.mark.usefixtures("_sign_in_enforced")
@pytest.mark.parametrize(("method", "path"), PROTECTED)
async def test_protected_operations_refuse_a_request_without_a_session(
    client, method, path
) -> None:
    response = await client.request(method, path, json={})

    assert response.status_code == 401, response.text


@pytest.mark.usefixtures("_sign_in_enforced")
@pytest.mark.parametrize(("method", "path"), PROTECTED)
async def test_protected_operations_refuse_a_forged_session(client, method, path) -> None:
    forged = jwt.encode(
        {"sub": "x", "aud": "authenticated", "exp": int(time.time()) + 600},
        "not-the-secret",
        algorithm="HS256",
    )

    response = await client.request(
        method, path, json={}, headers={"Authorization": f"Bearer {forged}"}
    )

    assert response.status_code == 401, response.text


@pytest.mark.usefixtures("_sign_in_enforced")
@pytest.mark.parametrize("status", [None, AccessStatus.PENDING, AccessStatus.REJECTED])
@pytest.mark.parametrize(("method", "path"), PROTECTED)
async def test_protected_operations_refuse_an_account_not_yet_approved(
    client, session, method, path, status
) -> None:
    subject = f"google|{uuid.uuid4()}"
    email = f"{uuid.uuid4().hex[:8]}@example.com"
    if status is not None:
        session.add(AppUser(subject=subject, email=email, status=status, role=AccessRole.MEMBER))
        await session.commit()

    response = await client.request(method, path, json={}, headers=_bearer(subject, email))

    assert response.status_code == 403, response.text


@pytest.mark.usefixtures("_sign_in_enforced")
async def test_an_approved_account_gets_through(client, session) -> None:
    subject = f"google|{uuid.uuid4()}"
    email = "approved@example.com"
    session.add(
        AppUser(subject=subject, email=email, status=AccessStatus.APPROVED, role=AccessRole.MEMBER)
    )
    await session.commit()

    response = await client.get("/api/datasets", headers=_bearer(subject, email))

    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+asyncpg://forecasting:@postgres:5432/forecasting",
        "postgresql+asyncpg://forecasting:forecasting@postgres:5432/forecasting",
        "postgresql+asyncpg://forecasting@postgres:5432/forecasting",
    ],
)
def test_production_refuses_a_local_database_without_its_own_password(url: str) -> None:
    with pytest.raises(ValidationError, match="POSTGRES_PASSWORD"):
        _production(database_url=url)


def test_production_starts_on_a_local_database_with_a_real_password() -> None:
    _production(database_url="postgresql+asyncpg://forecasting:9f2c7d1e@postgres:5432/forecasting")


def test_the_supabase_path_never_reads_the_local_password() -> None:
    _production(
        database_url="postgresql+asyncpg://forecasting:@postgres:5432/forecasting",
        supabase_db_url="postgresql://postgres:secret@db.abcdefgh.supabase.co:5432/postgres",
    )


def test_the_production_compose_file_has_no_default_database_password() -> None:
    body = (DEPLOY / "docker-compose.prod.yml").read_text()

    assert "POSTGRES_PASSWORD:-forecasting" not in body
    assert 'if [ -z "$${POSTGRES_PASSWORD}" ]' in body


def test_every_documented_setting_reaches_the_production_backend() -> None:
    documented = set(
        re.findall(
            r"^#?\s?([A-Z][A-Z0-9_]*)=",
            (DEPLOY / "env.production.example").read_text(),
            re.MULTILINE,
        )
    )
    known = {(field.alias or name).upper() for name, field in config.Settings.model_fields.items()}
    body = (DEPLOY / "docker-compose.prod.yml").read_text()
    missing = sorted(name for name in documented & known if f"{name}:" not in body)

    assert not missing, f"documented but never passed to the backend: {', '.join(missing)}"
    for name in (
        "FORECAST_CANDIDATE_BUDGET_SECONDS",
        "FORECAST_FIT_BUDGET_SECONDS",
        "TUNING_MAX_EVALUATIONS",
    ):
        assert f"{name}: ${{{name}:-" in body
