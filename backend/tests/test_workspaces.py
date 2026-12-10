from __future__ import annotations

import hashlib
import time
import uuid
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import jwt
import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from app.api.deps import requested_workspace
from app.core.config import settings
from app.core.workspace import DEFAULT_WORKSPACE_ID, HEADER, active, in_workspace
from app.database.base import utcnow
from app.database.sample_data import generate_csv_bytes
from app.database.session import session_scope
from app.models.entities import AppUser, DataAudit, ForecastRun, ServiceAccount
from app.models.enums import AccessRole, AccessStatus, RunStatus
from app.services import dataset_service, forecast_service, workspace_service
from app.workers import tasks

SECRET = "workspace-test-secret"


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


async def _acme(session: AsyncSession) -> uuid.UUID:
    workspace = await workspace_service.create(session, "Acme")
    await session.commit()
    return workspace.id


def _in(workspace_id: uuid.UUID) -> dict[str, str]:
    return {HEADER: str(workspace_id)}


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


async def _upload(
    client: AsyncClient, headers: dict[str, str] | None = None, name: str = "Panel"
) -> str:
    response = await client.post(
        "/api/datasets/upload",
        files={"file": (f"{name}.csv", generate_csv_bytes(), "text/csv")},
        data={"name": name},
        headers=headers or {},
    )
    assert response.status_code == 201, response.text
    return response.json()["dataset"]["id"]


async def _listed(client: AsyncClient, headers: dict[str, str] | None = None) -> list[str]:
    response = await client.get("/api/datasets", headers=headers or {})
    assert response.status_code == 200, response.text
    return [row["id"] for row in response.json()["rows"]]


async def _queued_run(session: AsyncSession, workspace_id: uuid.UUID) -> uuid.UUID:
    with in_workspace(workspace_id):
        dataset, _profile = await dataset_service.create_from_upload(
            session, generate_csv_bytes(), "acme.csv", name="Acme sales"
        )
        await session.commit()
        run = await forecast_service.create_run(
            session,
            dataset_id=dataset.id,
            name="Acme plan",
            horizon=3,
            max_folds=1,
            candidate_models=["seasonal_naive"],
        )
        await session.commit()
        return run.id


async def test_each_workspace_lists_and_finds_only_its_own_data(
    client: AsyncClient, session: AsyncSession
) -> None:
    acme = await _acme(session)
    ours = await _upload(client, name="Ours")
    theirs = await _upload(client, _in(acme), name="Theirs")

    assert await _listed(client) == [ours]
    assert await _listed(client, _in(acme)) == [theirs]

    assert (await client.get(f"/api/datasets/{theirs}")).status_code == 404
    assert (await client.get(f"/api/datasets/{ours}", headers=_in(acme))).status_code == 404
    assert (await client.get(f"/api/datasets/{theirs}", headers=_in(acme))).status_code == 200


async def test_nothing_in_another_workspace_can_be_changed_from_this_one(
    client: AsyncClient, session: AsyncSession
) -> None:
    acme = await _acme(session)
    theirs = await _upload(client, _in(acme), name="Theirs")

    deleted = await client.delete(f"/api/datasets/{theirs}", params={"confirm": "true"})
    started = await client.post("/api/forecasts/run", json={"dataset_id": theirs, "horizon": 3})

    assert deleted.status_code == 404
    assert started.status_code == 404
    assert await _listed(client, _in(acme)) == [theirs]
    async with session_scope() as fresh:
        assert await fresh.scalar(select(ForecastRun.id)) is None


async def test_connectors_and_their_imports_stay_in_their_workspace(
    client: AsyncClient, session: AsyncSession
) -> None:
    acme = await _acme(session)
    settings.ensure_directories()
    (settings.uploads_dir / "feed.csv").write_bytes(generate_csv_bytes())
    body = {"name": "Warehouse", "type": "csv", "config": {"file_path": "feed.csv"}}

    ours = await client.post("/api/connectors", json=body)
    theirs = await client.post("/api/connectors", json=body, headers=_in(acme))
    assert ours.status_code == theirs.status_code == 201, "one name, once per workspace"
    connector = theirs.json()["id"]

    refused = await client.post(
        f"/api/connectors/{connector}/import", json={"dataset_name": "Not ours"}
    )
    imported = await client.post(
        f"/api/connectors/{connector}/import",
        json={"dataset_name": "Acme sales"},
        headers=_in(acme),
    )

    assert refused.status_code == 404
    assert imported.status_code == 201, imported.text
    assert await _listed(client) == []
    assert await _listed(client, _in(acme)) == [imported.json()["id"]]
    assert [row["id"] for row in (await client.get("/api/connectors")).json()] == [
        ours.json()["id"]
    ]


async def test_an_export_and_its_file_are_reachable_only_from_their_workspace(
    client: AsyncClient, session: AsyncSession
) -> None:
    acme = await _acme(session)
    run_id = await _queued_run(session, acme)
    assert await forecast_service.execute_run(run_id) is RunStatus.COMPLETED

    assert (await client.get(f"/api/exports/{run_id}", params={"format": "csv"})).status_code == 404
    assert (await client.get(f"/api/forecasts/{run_id}/points")).status_code == 404

    issued = await client.get(f"/api/exports/{run_id}", params={"format": "csv"}, headers=_in(acme))
    assert issued.status_code == 200, issued.text
    export_id = issued.headers["x-export-id"]

    assert (await client.get(f"/api/exports/files/{export_id}")).status_code == 404
    again = await client.get(f"/api/exports/files/{export_id}", headers=_in(acme))
    assert again.content == issued.content


async def test_an_idempotency_key_never_replays_another_workspaces_run(
    client: AsyncClient, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def queued_only(_session: AsyncSession, _run: ForecastRun) -> None:
        return None

    monkeypatch.setattr(forecast_service, "dispatch_run", queued_only)
    acme = await _acme(session)
    ours = await _upload(client, name="Ours")
    theirs = await _upload(client, _in(acme), name="Theirs")
    key = {"Idempotency-Key": "nightly-2026-12-10"}

    first = await client.post(
        "/api/forecasts/run", json={"dataset_id": ours, "horizon": 3}, headers=key
    )
    second = await client.post(
        "/api/forecasts/run",
        json={"dataset_id": theirs, "horizon": 3},
        headers={**key, **_in(acme)},
    )

    assert first.status_code == second.status_code == 202, second.text
    assert first.json()["id"] != second.json()["id"]
    assert second.json()["dataset_id"] == theirs


async def test_a_job_runs_only_in_the_workspace_it_was_queued_for(session: AsyncSession) -> None:
    acme = await _acme(session)
    run_id = await _queued_run(session, acme)

    with in_workspace(DEFAULT_WORKSPACE_ID):
        assert await forecast_service.execute_run(run_id) is RunStatus.FAILED
    async with session_scope() as fresh:
        untouched = await fresh.get(ForecastRun, run_id)
        assert untouched is not None and untouched.status is RunStatus.PENDING

    assert (
        await forecast_service.execute_run(run_id) is RunStatus.COMPLETED
    ), "with no workspace given, the run is executed in its own"


async def test_a_queued_task_names_the_workspace_it_belongs_to(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[dict[str, Any]] = []

    def apply_async(*, args: list[Any], kwargs: dict[str, Any], task_id: str) -> SimpleNamespace:
        sent.append(kwargs)
        return SimpleNamespace(id=task_id)

    monkeypatch.setattr(settings, "celery_broker_url", "redis://127.0.0.1:1/0")
    monkeypatch.setattr(tasks.run_forecast_task, "apply_async", apply_async)
    acme = await _acme(session)
    run_id = await _queued_run(session, acme)

    run = await session.get(ForecastRun, run_id)
    assert run is not None
    await forecast_service.dispatch_run(session, run)

    assert sent == [{"workspace_id": str(acme)}]


async def test_scheduled_passes_visit_each_workspace_in_its_own_scope(
    session: AsyncSession,
) -> None:
    acme = await _acme(session)

    async def where() -> uuid.UUID | None:
        return active()

    async def failing_in_the_default() -> uuid.UUID | None:
        if active() == DEFAULT_WORKSPACE_ID:
            raise RuntimeError("this workspace's pass failed")
        return active()

    assert await workspace_service.across(where) == [DEFAULT_WORKSPACE_ID, acme]
    assert await workspace_service.across(failing_in_the_default) == [
        acme
    ], "one workspace failing does not starve the others"
    assert active() is None


def _request(method: str, path: str, query: str = "", **headers: str) -> Request:
    return Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "query_string": query.encode(),
            "headers": [(name.lower().encode(), value.encode()) for name, value in headers.items()],
        }
    )


def test_the_workspace_may_ride_in_the_url_only_on_a_stream() -> None:
    chosen = uuid.uuid4()
    query = f"workspace_id={chosen}"

    assert requested_workspace(_request("GET", "/api/forecasts/abc/events", query)) == chosen
    assert requested_workspace(_request("GET", "/api/datasets", query)) is None
    assert requested_workspace(_request("POST", "/api/forecasts/abc/events", query)) is None
    assert requested_workspace(_request("GET", "/api/datasets", **{HEADER: str(chosen)})) == chosen


async def test_a_workspace_that_is_malformed_or_missing_is_refused(client: AsyncClient) -> None:
    malformed = await client.get("/api/datasets", headers={HEADER: "not-a-uuid"})
    missing = await client.get("/api/datasets", headers=_in(uuid.uuid4()))

    assert malformed.status_code == 422
    assert missing.status_code == 404


@pytest.mark.usefixtures("_sign_in_enforced")
async def test_a_service_account_acts_only_in_its_workspace_with_only_its_grants(
    client: AsyncClient, session: AsyncSession
) -> None:
    acme = await _acme(session)
    _email, admin = await _person(session, AccessRole.ADMIN)
    ours = await _upload(client, admin, name="Ours")
    theirs = await _upload(client, {**admin, **_in(acme)}, name="Theirs")

    issued = await client.post(
        f"/api/workspaces/{acme}/service-accounts", json={"name": "nightly"}, headers=admin
    )
    assert issued.status_code == 201, issued.text
    token = issued.json()["token"]
    assert issued.json()["permissions"] == ["read"], "read only unless more is asked for"
    robot = {"Authorization": f"Bearer {token}"}

    assert await _listed(client, robot) == [theirs]
    assert (await client.get(f"/api/datasets/{ours}", headers=robot)).status_code == 404
    assert (
        await client.get("/api/datasets", headers={**robot, **_in(DEFAULT_WORKSPACE_ID)})
    ).status_code == 403

    upload = await client.post(
        "/api/datasets/upload",
        files={"file": ("x.csv", generate_csv_bytes(), "text/csv")},
        headers=robot,
    )
    assert upload.status_code == 403
    assert upload.json()["error"]["detail"]["permission"] == "dataset:write"
    assert (
        await client.get(f"/api/workspaces/{acme}/service-accounts", headers=robot)
    ).status_code == 403
    assert (
        await client.post("/api/auth/invite", json={"email": "x@example.com"}, headers=robot)
    ).status_code in {401, 403}

    listed = await client.get(f"/api/workspaces/{acme}/service-accounts", headers=admin)
    assert "token" not in listed.json()[0]
    assert listed.json()[0]["token_prefix"] == token[:12]
    stored = await session.scalar(select(ServiceAccount))
    assert stored is not None
    assert stored.token_hash == hashlib.sha256(token.encode()).hexdigest()
    assert stored.last_used_at is not None


@pytest.mark.usefixtures("_sign_in_enforced")
async def test_a_service_account_writes_into_its_own_workspace_and_is_audited_there(
    client: AsyncClient, session: AsyncSession
) -> None:
    acme = await _acme(session)
    _email, admin = await _person(session, AccessRole.ADMIN)
    issued = await client.post(
        f"/api/workspaces/{acme}/service-accounts",
        json={"name": "loader", "permissions": ["read", "dataset:write"]},
        headers=admin,
    )
    robot = {"Authorization": f"Bearer {issued.json()['token']}"}

    loaded = await _upload(client, robot, name="Loaded")

    assert await _listed(client, {**admin, **_in(acme)}) == [loaded]
    assert await _listed(client, admin) == []
    async with session_scope() as fresh:
        upload = await fresh.scalar(
            select(DataAudit).where(
                DataAudit.resource_type == "dataset", DataAudit.action == "upload"
            )
        )
    assert upload is not None and upload.workspace_id == acme
    assert upload.actor_email == f"service:{issued.json()['id']}"

    acme_audit = await client.get("/api/audit/changes", headers={**admin, **_in(acme)})
    default_audit = await client.get("/api/audit/changes", headers=admin)
    assert "dataset" in {row["resource_type"] for row in acme_audit.json()["rows"]}
    assert "dataset" not in {row["resource_type"] for row in default_audit.json()["rows"]}


@pytest.mark.usefixtures("_sign_in_enforced")
async def test_a_revoked_or_expired_credential_is_refused(
    client: AsyncClient, session: AsyncSession
) -> None:
    acme = await _acme(session)
    _email, admin = await _person(session, AccessRole.ADMIN)
    first = await client.post(
        f"/api/workspaces/{acme}/service-accounts", json={"name": "first"}, headers=admin
    )
    second = await client.post(
        f"/api/workspaces/{acme}/service-accounts",
        json={"name": "second", "expires_in_days": 30},
        headers=admin,
    )
    robot = {"Authorization": f"Bearer {first.json()['token']}"}
    expiring = {"Authorization": f"Bearer {second.json()['token']}"}
    assert (await client.get("/api/datasets", headers=robot)).status_code == 200

    revoked = await client.delete(
        f"/api/workspaces/{acme}/service-accounts/{first.json()['id']}", headers=admin
    )
    assert revoked.status_code == 200 and revoked.json()["revoked_at"] is not None
    assert (await client.get("/api/datasets", headers=robot)).status_code == 401

    account = await session.get(ServiceAccount, uuid.UUID(second.json()["id"]))
    assert account is not None
    account.expires_at = utcnow() - timedelta(minutes=1)
    await session.commit()
    assert (await client.get("/api/datasets", headers=expiring)).status_code == 401


@pytest.mark.usefixtures("_sign_in_enforced")
async def test_a_credential_cannot_be_given_more_than_workspace_data(
    client: AsyncClient, session: AsyncSession
) -> None:
    acme = await _acme(session)
    _email, admin = await _person(session, AccessRole.ADMIN)

    refused = await client.post(
        f"/api/workspaces/{acme}/service-accounts",
        json={"name": "too-much", "permissions": ["read", "user:manage"]},
        headers=admin,
    )

    assert refused.status_code == 422
    assert refused.json()["error"]["detail"]["refused"] == ["user:manage"]
    assert await session.scalar(select(ServiceAccount)) is None


@pytest.mark.usefixtures("_sign_in_enforced")
async def test_people_reach_only_the_workspaces_they_were_given(
    client: AsyncClient, session: AsyncSession
) -> None:
    acme = await _acme(session)
    _admin_email, admin = await _person(session, AccessRole.ADMIN)
    email, member = await _person(session, AccessRole.MEMBER)
    in_acme = {**member, **_in(acme)}

    assert (await client.get("/api/datasets", headers=member)).status_code == 200
    assert (await client.get("/api/datasets", headers=in_acme)).status_code == 403

    added = await client.put(
        f"/api/workspaces/{acme}/members", json={"email": email, "role": "viewer"}, headers=admin
    )
    assert added.status_code == 200, added.text
    assert (await client.get("/api/datasets", headers=in_acme)).status_code == 200
    assert (
        await client.post(
            "/api/datasets/upload",
            files={"file": ("x.csv", generate_csv_bytes(), "text/csv")},
            headers=in_acme,
        )
    ).status_code == 403, "a viewer in Acme"
    await _upload(client, member, name="Still a member here")

    names = [row["name"] for row in (await client.get("/api/workspaces", headers=member)).json()]
    assert names == ["Default", "Acme"]

    confined = await client.put(
        f"/api/workspaces/{acme}/members",
        json={"email": email, "role": "member", "confined": True},
        headers=admin,
    )
    assert confined.json()["confined"] is True
    assert (
        await client.get("/api/datasets", headers={**member, **_in(DEFAULT_WORKSPACE_ID)})
    ).status_code == 403
    mine = (await client.get("/api/workspaces", headers=member)).json()
    assert [(row["name"], row["current"]) for row in mine] == [("Acme", True)]
    await _upload(client, member, name="Lands in Acme")
    assert len(await _listed(client, {**admin, **_in(acme)})) == 1

    assert (
        await client.put(
            f"/api/workspaces/{acme}/members",
            json={"email": email, "role": "member"},
            headers=member,
        )
    ).status_code == 403
