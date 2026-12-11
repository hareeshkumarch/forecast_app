from __future__ import annotations

import logging
import sys
import time
import uuid
from datetime import timedelta

import jwt
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.log_buffer import LogBuffer, buffer
from app.database.base import utcnow
from app.models.entities import (
    AppUser,
    Connector,
    ConnectorSync,
    Dataset,
    ForecastRun,
    Workspace,
)
from app.models.enums import (
    AccessRole,
    AccessStatus,
    ConnectorType,
    DatasetStatus,
    ForecastFrequency,
    PlanTrigger,
    RunStatus,
)

SECRET = "activity-test-secret-of-at-least-32-bytes"


def _record(level: int, message: str, *, exc_info=None) -> logging.LogRecord:
    return logging.LogRecord("app.test", level, __file__, 1, message, None, exc_info)


def test_the_buffer_keeps_the_newest_lines_and_filters_them() -> None:
    kept = LogBuffer(capacity=3)
    for index, level in enumerate((logging.DEBUG, logging.INFO, logging.WARNING, logging.ERROR)):
        kept.handle(_record(level, f"line {index}"))

    assert [entry.message for entry in kept.recent()] == ["line 3", "line 2", "line 1"]
    assert [entry.message for entry in kept.recent(level=logging.WARNING)] == ["line 3", "line 2"]
    assert [entry.message for entry in kept.recent(search="LINE 1")] == ["line 1"]
    assert [entry.message for entry in kept.recent(limit=1)] == ["line 3"]
    assert [entry.id for entry in kept.recent()] == [4, 3, 2]


def test_the_buffer_keeps_the_end_of_a_traceback() -> None:
    kept = LogBuffer()
    try:
        raise RuntimeError("deep failure")
    except RuntimeError:
        kept.handle(_record(logging.ERROR, "it broke", exc_info=sys.exc_info()))

    (entry,) = kept.recent(search="deep failure")
    assert entry.exception is not None and entry.exception.endswith("RuntimeError: deep failure")


async def test_the_server_log_is_readable_newest_first(client) -> None:
    marker = uuid.uuid4().hex
    logging.getLogger("app.activity.test").warning("first %s", marker)
    logging.getLogger("app.activity.test").error("second %s", marker)

    response = await client.get("/api/activity/logs", params={"search": marker})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["capacity"] == buffer.capacity
    assert [(entry["level"], entry["message"]) for entry in body["entries"]] == [
        ("ERROR", f"second {marker}"),
        ("WARNING", f"first {marker}"),
    ]
    only_errors = await client.get(
        "/api/activity/logs", params={"search": marker, "level": "ERROR"}
    )
    assert [entry["level"] for entry in only_errors.json()["entries"]] == ["ERROR"]


async def test_polling_the_activity_view_does_not_fill_the_log(client) -> None:
    await client.get("/api/datasets")
    await client.get("/api/activity")
    await client.get("/api/activity/logs")

    assert buffer.recent(search="GET /api/datasets -> 200", limit=1)
    assert buffer.recent(search="/api/activity") == []


async def test_activity_shows_what_is_running_who_started_it_and_who_is_around(
    client, session: AsyncSession
) -> None:
    now = utcnow()
    analyst = AppUser(
        subject="google|analyst",
        email="analyst@example.com",
        status=AccessStatus.APPROVED,
        role=AccessRole.MEMBER,
        last_seen_at=now - timedelta(seconds=30),
    )
    away = AppUser(
        subject="google|away",
        email="away@example.com",
        status=AccessStatus.APPROVED,
        role=AccessRole.VIEWER,
        last_seen_at=now - timedelta(hours=2),
    )
    never = AppUser(subject="google|never", email="never@example.com")
    dataset = Dataset(name="Weekly sales", status=DatasetStatus.READY)
    connector = Connector(name="Warehouse", type=ConnectorType.POSTGRESQL)
    session.add_all([analyst, away, never, dataset, connector])
    await session.flush()

    def run(name: str, status: RunStatus, **fields) -> ForecastRun:
        return ForecastRun(
            dataset_id=dataset.id,
            name=name,
            time_column="week",
            target_column="units",
            frequency=ForecastFrequency.WEEKLY,
            horizon=4,
            status=status,
            **fields,
        )

    session.add_all(
        [
            run(
                "live",
                RunStatus.RUNNING,
                created_by_user_id=analyst.id,
                stage="training",
                progress=0.4,
                started_at=now - timedelta(seconds=20),
                heartbeat_at=now - timedelta(seconds=5),
            ),
            run(
                "stuck",
                RunStatus.RUNNING,
                started_at=now - timedelta(hours=1),
                heartbeat_at=now - timedelta(hours=1),
            ),
            run("queued", RunStatus.PENDING, plan_trigger=PlanTrigger.SCHEDULE),
            run("done", RunStatus.COMPLETED, created_by_user_id=away.id, completed_at=now),
            run("broke", RunStatus.FAILED, error_message="No rows left after filtering."),
            ConnectorSync(
                connector_id=connector.id,
                dataset_id=dataset.id,
                created_by_user_id=analyst.id,
                row_limit=1000,
                running_since=now - timedelta(seconds=10),
            ),
        ]
    )
    await session.commit()

    response = await client.get("/api/activity")

    assert response.status_code == 200, response.text
    body = response.json()
    running = {item["name"]: item for item in body["running"]}
    assert set(running) == {"live", "stuck", "queued"}
    assert running["live"]["started_by"] == "analyst@example.com"
    assert running["live"]["dataset"] == "Weekly sales"
    assert running["live"]["workspace"] == "Default"
    assert running["live"]["stage"] == "training"
    assert not running["live"]["stalled"]
    assert running["stuck"]["stalled"]
    assert not running["queued"]["stalled"]
    assert running["queued"]["trigger"] == "schedule"
    recent = {item["name"]: item for item in body["recent"]}
    assert set(recent) == {"done", "broke"}
    assert recent["done"]["started_by"] == "away@example.com"
    assert recent["broke"]["error_message"] == "No rows left after filtering."
    (sync,) = body["syncs"]
    assert (sync["connector"], sync["dataset"], sync["started_by"]) == (
        "Warehouse",
        "Weekly sales",
        "analyst@example.com",
    )
    assert [(person["email"], person["online"]) for person in body["people"]] == [
        ("analyst@example.com", True),
        ("away@example.com", False),
    ]


async def test_activity_spans_every_workspace(client, session: AsyncSession) -> None:
    elsewhere = Workspace(name="Retail EU")
    session.add(elsewhere)
    await session.flush()
    dataset = Dataset(name="EU stores", status=DatasetStatus.READY, workspace_id=elsewhere.id)
    session.add(dataset)
    await session.flush()
    session.add(
        ForecastRun(
            workspace_id=elsewhere.id,
            dataset_id=dataset.id,
            name="eu weekly",
            time_column="week",
            target_column="units",
            frequency=ForecastFrequency.WEEKLY,
            horizon=4,
            status=RunStatus.RUNNING,
        )
    )
    await session.commit()

    response = await client.get("/api/activity")

    assert [(run["name"], run["workspace"]) for run in response.json()["running"]] == [
        ("eu weekly", "Retail EU")
    ]


@pytest.fixture
def _sign_in_enforced():
    original = (
        settings.auth_enabled,
        settings.auth_require_approval,
        settings.supabase_jwt_secret,
        settings.auth_admin_emails_raw,
    )
    settings.auth_enabled = True
    settings.auth_require_approval = True
    settings.supabase_jwt_secret = SECRET
    settings.auth_admin_emails_raw = ""
    yield
    (
        settings.auth_enabled,
        settings.auth_require_approval,
        settings.supabase_jwt_secret,
        settings.auth_admin_emails_raw,
    ) = original


async def _headers(session: AsyncSession, role: AccessRole) -> dict[str, str]:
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
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.usefixtures("_sign_in_enforced")
@pytest.mark.parametrize("path", ["/api/activity", "/api/activity/logs"])
async def test_only_an_administrator_can_watch(client, session: AsyncSession, path: str) -> None:
    member = await _headers(session, AccessRole.MEMBER)
    admin = await _headers(session, AccessRole.ADMIN)

    refused = await client.get(path, headers=member)
    allowed = await client.get(path, headers=admin)
    anonymous = await client.get(path)

    assert refused.status_code == 403
    assert refused.json()["error"]["detail"]["permission"] == "audit:read"
    assert allowed.status_code == 200
    assert anonymous.status_code == 401
