from __future__ import annotations

import io
import json
import logging
from collections.abc import Callable, Iterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from app.api import deps
from app.core.auth import AuthenticatedUser
from app.core.config import settings
from app.core.errors import NotFoundError, register_error_handlers
from app.core.logging import _ContextFilter, _JsonFormatter, bind, log_context
from app.core.middleware import RequestContextMiddleware
from app.models.enums import RunStatus
from app.services import forecast_service
from tests.test_durable_dispatch import _queued_run

Lines = Callable[[], list[dict[str, object]]]


@pytest.fixture
def json_log() -> Iterator[Lines]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(_ContextFilter())
    handler.setFormatter(_JsonFormatter())
    handler.setLevel(logging.INFO)
    root = logging.getLogger()
    previous = root.level
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    try:
        yield lambda: [json.loads(line) for line in stream.getvalue().splitlines()]
    finally:
        root.removeHandler(handler)
        root.setLevel(previous)


def _events(lines: list[dict[str, object]], event: str) -> list[dict[str, object]]:
    return [line for line in lines if line.get("event") == event]


def test_bound_fields_and_extras_reach_the_json_line(json_log: Lines) -> None:
    with log_context(run_id="run-1"):
        bind(user="ana@example.com")
        logging.getLogger("app.test").info(
            "done",
            extra={
                "duration_s": 3.5,
                "model": None,
                "level": "spoofed",
                "color_message": "\x1b[1m",
            },
        )

    [line] = json_log()
    assert line["message"] == "done"
    assert line["run_id"] == "run-1"
    assert line["user"] == "ana@example.com"
    assert line["duration_s"] == 3.5
    assert line["level"] == "INFO"
    assert "model" not in line
    assert "color_message" not in line


def test_binding_outside_a_context_is_dropped(json_log: Lines) -> None:
    bind(user="nobody@example.com")
    logging.getLogger("app.test").info("outside")

    [line] = json_log()
    assert "user" not in line


def test_fields_bound_in_one_context_do_not_leak_into_the_next(json_log: Lines) -> None:
    with log_context():
        bind(user="ana@example.com")
    with log_context():
        logging.getLogger("app.test").info("fresh")

    [line] = json_log()
    assert "user" not in line


def _probe() -> FastAPI:
    probe = FastAPI()
    probe.add_middleware(RequestContextMiddleware)
    register_error_handlers(probe)

    @probe.get("/items/{item_id}")
    async def _item(item_id: str) -> dict[str, str]:
        bind(user="ana@example.com")
        if item_id == "missing":
            raise NotFoundError("No such item.")
        if item_id == "broken":
            raise RuntimeError("the wheels came off")
        return {"id": item_id}

    return probe


@pytest.fixture
async def probe_client():
    transport = ASGITransport(app=_probe(), raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


async def _access_line(probe_client: AsyncClient, json_log: Lines, path: str) -> dict:
    await probe_client.get(path)
    return next(line for line in json_log() if line["logger"] == "app.core.middleware")


async def test_a_request_is_logged_with_who_what_and_how_long(probe_client, json_log) -> None:
    line = await _access_line(probe_client, json_log, "/items/42")

    assert line["level"] == "INFO"
    assert line["user"] == "ana@example.com"
    assert line["method"] == "GET"
    assert line["path"] == "/items/42"
    assert line["route"] == "/items/{item_id}"
    assert line["status"] == 200
    assert isinstance(line["duration_ms"], float)


async def test_a_client_error_is_logged_as_a_warning(probe_client, json_log) -> None:
    line = await _access_line(probe_client, json_log, "/items/missing")

    assert line["level"] == "WARNING"
    assert line["status"] == 404


async def test_a_server_error_is_logged_as_an_error_with_its_trace(probe_client, json_log) -> None:
    line = await _access_line(probe_client, json_log, "/items/broken")

    assert line["level"] == "ERROR"
    assert line["status"] == 500
    assert line["user"] == "ana@example.com"
    assert "the wheels came off" in str(line["exception"])


async def test_the_signed_in_user_is_bound_to_the_request(monkeypatch, json_log) -> None:
    async def verified(token: str) -> AuthenticatedUser:
        assert token == "session-token"
        return AuthenticatedUser(id="user-1", email="ana@example.com")

    monkeypatch.setattr(settings, "auth_enabled", True)
    monkeypatch.setattr(deps, "verify_token", verified)
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/datasets",
            "headers": [(b"authorization", b"Bearer session-token")],
            "query_string": b"",
        }
    )

    with log_context():
        await deps.current_user(request)
        logging.getLogger("app.test").info("after sign-in")

    [line] = json_log()
    assert line["user"] == "ana@example.com"


async def test_a_run_reports_requested_started_and_completed(
    session: AsyncSession, json_log: Lines
) -> None:
    run_id = await _queued_run(session)
    attempt = await forecast_service.claim_attempt(run_id)
    assert attempt is not None

    async def work() -> RunStatus:
        assert await forecast_service.checkpoint_progress(run_id, 0.1, "aggregating", "Reading")
        logging.getLogger("app.test").info("fitting")
        assert await forecast_service.complete_run(run_id)
        return RunStatus.COMPLETED

    assert await forecast_service.run_attempt(attempt, work()) is RunStatus.COMPLETED

    lines = json_log()
    [requested] = _events(lines, "run_requested")
    [started] = _events(lines, "run_started")
    [completed] = _events(lines, "run_completed")
    assert requested["run_id"] == str(run_id)
    assert requested["dataset"] == "durable"
    assert started["attempt"] == 1
    assert completed["run_id"] == str(run_id)
    assert isinstance(completed["duration_s"], float)
    [fitting] = [line for line in lines if line["message"] == "fitting"]
    assert fitting["run_id"] == str(run_id)


async def test_a_failed_run_reports_why(session: AsyncSession, json_log: Lines) -> None:
    run_id = await _queued_run(session)
    attempt = await forecast_service.claim_attempt(run_id)
    assert attempt is not None

    async def explode() -> RunStatus:
        raise RuntimeError("model exploded")

    assert await forecast_service.run_attempt(attempt, explode()) is RunStatus.FAILED

    [failed] = _events(json_log(), "run_failed")
    assert failed["level"] == "ERROR"
    assert failed["run_id"] == str(run_id)
    assert failed["error"] == "model exploded"
