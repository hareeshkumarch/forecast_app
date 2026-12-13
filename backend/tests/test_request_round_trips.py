from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import event

from app.core.auth import AuthenticatedUser
from app.database import session as db
from app.database.session import SessionFactory, engine
from app.models.entities import AppUser
from app.models.enums import AccessRole, AccessStatus
from app.services import user_service


@contextmanager
def _statements() -> Iterator[list[str]]:
    seen: list[str] = []

    def record(_conn, _cursor, statement, *_rest) -> None:
        seen.append(" ".join(statement.split()))

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)


def _reads_of_the_account(statements: list[str]) -> int:
    return sum(1 for statement in statements if "FROM app_users" in statement)


async def _account(subject: str) -> AuthenticatedUser:
    async with SessionFactory() as session:
        session.add(
            AppUser(
                subject=subject,
                email=f"{subject}@example.com",
                status=AccessStatus.APPROVED,
                role=AccessRole.MEMBER,
            )
        )
        await session.commit()
    return AuthenticatedUser(id=subject, email=f"{subject}@example.com", name=subject)


async def test_a_new_session_sends_nothing_until_it_reads(monkeypatch) -> None:
    async with SessionFactory() as session:
        monkeypatch.setattr(db, "_TIMEOUTS_APPLY", True)
        with _statements() as sent:
            await db._limit(session, 30.0)
        monkeypatch.setattr(db, "_TIMEOUTS_APPLY", False)

        assert sent == []
        assert not session.in_transaction(), "a request that never reads would hold a connection"
        assert session.info[db._BUDGET] == 30.0


async def test_a_transaction_already_open_is_given_the_budget_at_once(monkeypatch) -> None:
    monkeypatch.setattr(db, "_TIMEOUTS_APPLY", True)

    class _Open:
        def __init__(self) -> None:
            self.info: dict[str, object] = {}
            self.statements: list[str] = []

        def in_transaction(self) -> bool:
            return True

        async def execute(self, clause, *_args, **_kwargs) -> None:
            self.statements.append(str(clause))

    session = _Open()

    await db._limit(session, 30.0)  # type: ignore[arg-type]

    assert session.statements == ["SET LOCAL statement_timeout = 30000"]


async def test_the_budget_is_set_once_when_the_first_read_begins(monkeypatch) -> None:
    monkeypatch.setattr(db, "_TIMEOUTS_APPLY", True)

    class _Connection:
        def __init__(self) -> None:
            self.statements: list[str] = []

        def exec_driver_sql(self, statement: str) -> None:
            self.statements.append(statement)

    class _Fresh:
        def __init__(self) -> None:
            self.info: dict[str, object] = {}
            self.statements: list[str] = []

        def in_transaction(self) -> bool:
            return False

        async def execute(self, clause, *_args, **_kwargs) -> None:
            self.statements.append(str(clause))

    session = _Fresh()
    connection = _Connection()

    await db._limit(session, 30.0)  # type: ignore[arg-type]
    db._rearm_statement_timeout(session, None, connection)

    assert session.statements + connection.statements == ["SET LOCAL statement_timeout = 30000"]


async def test_an_account_is_read_once_for_the_whole_request() -> None:
    user = await _account("once")

    async with SessionFactory() as session:
        with _statements() as sent:
            first = await user_service.status_of(session, user)
            second = await user_service.status_of(session, user)
            third = await user_service.status_of(session, user)

        assert first is not None and first.status is AccessStatus.APPROVED
        assert second is first and third is first
        assert _reads_of_the_account(sent) == 1


async def test_a_rollback_makes_the_account_be_read_again() -> None:
    user = await _account("rolled-back")

    async with SessionFactory() as session:
        await user_service.status_of(session, user)
        await session.rollback()

        with _statements() as sent:
            row = await user_service.status_of(session, user)

        assert row is not None and row.role is AccessRole.MEMBER
        assert _reads_of_the_account(sent) == 1


async def test_another_session_does_not_inherit_the_answer() -> None:
    user = await _account("per-session")

    async with SessionFactory() as session:
        await user_service.status_of(session, user)

    async with SessionFactory() as session:
        with _statements() as sent:
            await user_service.status_of(session, user)

        assert _reads_of_the_account(sent) == 1


async def test_an_account_that_does_not_exist_yet_is_looked_up_each_time() -> None:
    stranger = AuthenticatedUser(id="nobody", email="nobody@example.com", name="Nobody")

    async with SessionFactory() as session:
        with _statements() as sent:
            assert await user_service.status_of(session, stranger) is None
            assert await user_service.status_of(session, stranger) is None

        assert _reads_of_the_account(sent) == 2
