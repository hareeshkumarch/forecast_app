from __future__ import annotations

import json
import time
import uuid

import jwt
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.database.sample_data import generate_csv_bytes
from app.models.entities import AppUser, DataAudit
from app.models.enums import AccessRole, AccessStatus, ForecastFrequency, RunStatus
from app.services import audit_service, dataset_service, forecast_service

SECRET = "data-audit-test-secret"

EXEMPT = {
    ("POST", "/api/connectors/test"),
    ("POST", "/api/forecasts/{run_id}/simulate"),
    ("POST", "/api/insights/check"),
}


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


async def _person(session: AsyncSession, role: AccessRole) -> tuple[str, dict[str, str]]:
    subject = f"google|{uuid.uuid4()}"
    email = f"{role.value}-{uuid.uuid4().hex[:6]}@example.com"
    session.add(AppUser(subject=subject, email=email, status=AccessStatus.APPROVED, role=role))
    await session.commit()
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
    return email, {"Authorization": f"Bearer {token}"}


async def _entries(session: AsyncSession, **filters: object) -> list[DataAudit]:
    _total, rows = await audit_service.history(session, **filters)  # type: ignore[arg-type]
    return rows


async def _upload(client) -> str:
    response = await client.post(
        "/api/datasets/upload",
        files={"file": ("panel.csv", generate_csv_bytes(), "text/csv")},
        data={"name": "Panel"},
    )
    assert response.status_code == 201, response.text
    return response.json()["dataset"]["id"]


async def test_uploading_and_deleting_a_dataset_records_who_what_and_how_it_went(
    client, session: AsyncSession
) -> None:
    dataset_id = await _upload(client)

    deleted = await client.delete(f"/api/datasets/{dataset_id}", params={"confirm": "true"})

    assert deleted.status_code == 204
    rows = await _entries(session, resource_type="dataset", resource_id=dataset_id)
    assert [(row.action, row.outcome, row.status_code) for row in rows] == [
        ("delete", "succeeded", 204),
        ("upload", "succeeded", 201),
    ]
    assert {row.resource_name for row in rows} == {"Panel"}
    assert {row.workspace for row in rows} == {settings.workspace_name}
    assert rows[0].detail == {"confirm": True}
    assert rows[1].detail is not None and rows[1].detail["file"] == "panel.csv"
    assert all(row.at is not None for row in rows)


async def test_a_refused_change_is_recorded_with_its_status(client, session: AsyncSession) -> None:
    missing = uuid.uuid4()

    response = await client.delete(f"/api/datasets/{missing}")

    assert response.status_code == 404
    rows = await _entries(session, resource_id=str(missing))
    assert [(row.resource_type, row.action, row.outcome, row.status_code) for row in rows] == [
        ("dataset", "delete", "refused", 404)
    ]


@pytest.mark.usefixtures("_sign_in_enforced")
async def test_a_change_the_actor_may_not_make_is_recorded_against_them(
    client, session: AsyncSession
) -> None:
    viewer, headers = await _person(session, AccessRole.VIEWER)
    target = uuid.uuid4()

    response = await client.delete(f"/api/forecasts/{target}", headers=headers)

    assert response.status_code == 403
    rows = await _entries(session, resource_id=str(target))
    assert [(row.actor_email, row.action, row.outcome, row.status_code) for row in rows] == [
        (viewer, "delete", "refused", 403)
    ]


async def test_connector_credentials_never_reach_the_audit(client, session: AsyncSession) -> None:
    created = await client.post(
        "/api/connectors",
        json={
            "name": "Warehouse",
            "type": "postgresql",
            "config": {"host": "db.example.com", "port": 5432, "database": "analytics"},
            "credentials": {"username": "reader", "password": "super-secret-value"},
        },
    )
    connector_id = created.json()["id"]
    updated = await client.patch(
        f"/api/connectors/{connector_id}",
        json={"credentials": {"username": "writer", "password": "rotated-secret-value"}},
    )
    removed = await client.delete(f"/api/connectors/{connector_id}")

    assert (created.status_code, updated.status_code, removed.status_code) == (201, 200, 204)
    rows = await _entries(session, resource_type="connector")
    assert [(row.action, row.resource_id) for row in rows] == [
        ("delete", connector_id),
        ("update", connector_id),
        ("create", connector_id),
    ]
    assert {row.resource_name for row in rows} == {"Warehouse"}
    assert rows[1].detail == {"changed": ["credentials"]}
    recorded = json.dumps([row.detail for row in rows]) + repr([vars(row) for row in rows])
    for secret in ("super-secret-value", "rotated-secret-value", "reader", "writer"):
        assert secret not in recorded


async def test_mapping_changes_are_recorded_with_the_roles_chosen(
    client, session: AsyncSession
) -> None:
    dataset_id = await _upload(client)

    response = await client.post(
        f"/api/datasets/{dataset_id}/mapping",
        json={
            "date_col": "order_date",
            "target_col": "units_sold",
            "series_keys": ["region"],
            "covariates": [],
        },
    )

    assert response.status_code == 200, response.text
    rows = await _entries(session, resource_type="mapping")
    assert len(rows) == 1
    assert (rows[0].action, rows[0].resource_id, rows[0].resource_name) == (
        "accept",
        dataset_id,
        "Panel",
    )
    assert rows[0].detail is not None
    assert rows[0].detail["target"] == "units_sold"
    assert rows[0].detail["series"] == ["region"]


async def test_a_forecast_run_is_recorded_when_started_scored_and_finished(
    client, session: AsyncSession
) -> None:
    dataset_id = await _upload(client)
    started = await client.post(
        "/api/forecasts/run",
        json={"dataset_id": dataset_id, "name": "Q3", "horizon": 3, "max_folds": 1},
    )
    run_id = started.json()["id"]
    running = forecast_service._background_tasks.get(uuid.UUID(run_id))
    if running is not None:
        await running
    else:
        await forecast_service.execute_run(uuid.UUID(run_id))
    scored = await client.post(f"/api/forecasts/{run_id}/score")

    rows = await _entries(session, resource_type="forecast_run", resource_id=run_id)
    by_action = {row.action: row for row in rows}

    assert started.status_code == 202, started.text
    assert {"start", "finish", "score"} <= set(by_action)
    assert by_action["start"].resource_name == "Q3"
    assert by_action["start"].detail is not None
    assert by_action["start"].detail["dataset_id"] == dataset_id
    assert by_action["finish"].outcome == "succeeded"
    assert by_action["finish"].actor_email is None
    assert by_action["score"].status_code == scored.status_code
    assert by_action["score"].resource_name == "Q3"


async def test_a_failed_run_records_why_it_failed(session: AsyncSession) -> None:
    dataset, _profile = await dataset_service.create_from_upload(
        session, generate_csv_bytes(), "panel.csv", name="Panel"
    )
    run = await forecast_service.create_run(
        session,
        dataset_id=dataset.id,
        target_column="revenue",
        group_by=[],
        frequency=ForecastFrequency.WEEKLY,
        horizon=3,
        max_folds=1,
    )
    run_id = run.id
    await session.commit()

    status = await forecast_service.execute_run(run_id)

    rows = await _entries(session, resource_type="forecast_run", resource_id=str(run_id))
    assert status is RunStatus.FAILED
    assert [(row.action, row.outcome) for row in rows] == [("finish", "failed")]
    assert rows[0].detail is not None and "cannot be forecast" in rows[0].detail["error"]


async def test_the_audit_view_filters_by_resource_outcome_and_actor(
    client, session: AsyncSession
) -> None:
    for resource_type, outcome, actor in [
        ("connector", audit_service.Outcome.REFUSED, "ana@example.com"),
        ("connector", audit_service.Outcome.SUCCEEDED, "ana@example.com"),
        ("connector", audit_service.Outcome.REFUSED, "bo@example.com"),
        ("dataset", audit_service.Outcome.REFUSED, "ana@example.com"),
    ]:
        await audit_service.record(
            resource_type=resource_type, action="update", outcome=outcome, actor_email=actor
        )

    response = await client.get(
        "/api/audit/changes",
        params={"resource_type": "connector", "outcome": "refused", "actor": "ANA"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 1
    assert body["workspace"] == settings.workspace_name
    assert [(row["actor_email"], row["outcome"]) for row in body["rows"]] == [
        ("ana@example.com", "refused")
    ]
    assert {"dataset", "connector", "mapping", "forecast_run"} <= set(body["resource_types"])

    paged = (await client.get("/api/audit/changes", params={"limit": 2})).json()
    assert paged["total"] == 4
    assert len(paged["rows"]) == 2


@pytest.mark.usefixtures("_sign_in_enforced")
async def test_only_an_audit_reader_can_open_the_view(client, session: AsyncSession) -> None:
    _member, member_headers = await _person(session, AccessRole.MEMBER)
    _admin, admin_headers = await _person(session, AccessRole.ADMIN)

    refused = await client.get("/api/audit/changes", headers=member_headers)
    allowed = await client.get("/api/audit/changes", headers=admin_headers)

    assert refused.status_code == 403
    assert allowed.status_code == 200


def test_secret_looking_keys_are_dropped_wherever_they_sit() -> None:
    cleaned = audit_service.scrubbed(
        {
            "name": "Warehouse",
            "api_key": "k",
            "nested": {"Password": "p", "table": "orders", "items": [{"token": "t", "n": 1}]},
            "long": "x" * 1000,
        }
    )

    assert cleaned == {
        "name": "Warehouse",
        "nested": {"table": "orders", "items": [{"n": 1}]},
        "long": "x" * audit_service.MAX_TEXT,
    }


def test_every_data_changing_route_is_audited_or_deliberately_exempt() -> None:
    from fastapi.routing import APIRoute

    from app.main import app

    unaudited = [
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute) and route.path.startswith("/api/")
        for method in sorted(route.methods - audit_service.READ_METHODS)
        if route.endpoint not in audit_service.AUDITED
        and not route.path.startswith("/api/auth/")
        and (method, route.path) not in EXEMPT
    ]

    assert not unaudited, f"data-changing routes that leave no audit trail: {unaudited}"
