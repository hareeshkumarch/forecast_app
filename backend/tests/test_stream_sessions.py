from __future__ import annotations

import uuid

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import text

from app.api import deps
from app.core import workspace
from app.core.auth import ANONYMOUS, ForbiddenError
from app.main import app

STREAMS = {"/api/auth/events", "/api/forecasts/{run_id}/events"}


def _guards(dependant) -> set[str]:
    names: set[str] = set()
    for dependency in dependant.dependencies:
        call = getattr(dependency, "call", None)
        if call is not None:
            names.add(call.__name__)
        names |= _guards(dependency)
    return names


def _stream_routes() -> list[APIRoute]:
    return [
        route
        for route in app.routes
        if isinstance(route, APIRoute) and route.path.endswith(deps.STREAM_SUFFIX)
    ]


def test_every_stream_is_accounted_for() -> None:
    assert {route.path for route in _stream_routes()} == STREAMS


def test_no_stream_keeps_the_request_session_for_its_lifetime() -> None:
    for route in _stream_routes():
        assert "get_session" not in _guards(route.dependant), route.path


def test_the_progress_stream_is_still_guarded() -> None:
    route = next(r for r in _stream_routes() if r.path == "/api/forecasts/{run_id}/events")
    guards = _guards(route.dependant)

    assert "permitted_to_stream" in guards
    assert "permitted" not in guards


class _Request:
    method = "GET"

    class url:
        path = "/api/forecasts/abc/events"


async def test_the_stream_guard_closes_its_session_before_the_stream_starts(monkeypatch) -> None:
    chosen = uuid.uuid4()
    opened = []

    async def authorised(_request, session):
        opened.append(session)
        await session.execute(text("SELECT 1"))
        assert session.in_transaction()
        return ANONYMOUS, chosen

    monkeypatch.setattr(deps, "_authorised", authorised)

    guard = deps.permitted_to_stream(_Request())  # type: ignore[arg-type]
    user = await guard.__anext__()

    assert user is ANONYMOUS
    assert not opened[0].in_transaction(), "the stream would hold a connection while it is open"
    assert workspace.active() == chosen

    with pytest.raises(StopAsyncIteration):
        await guard.__anext__()
    assert workspace.active() is None


async def test_a_refused_stream_never_reaches_the_workspace(monkeypatch) -> None:
    async def authorised(_request, _session):
        raise ForbiddenError("This account is not allowed to see this.")

    monkeypatch.setattr(deps, "_authorised", authorised)

    guard = deps.permitted_to_stream(_Request())  # type: ignore[arg-type]
    with pytest.raises(ForbiddenError):
        await guard.__anext__()
    assert workspace.active() is None
