from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from httpx import AsyncClient
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.exc import ProgrammingError

from app.database import session as db
from app.database.exposure import lock_down, reachable_tables
from app.database.session import active_target

ON_POSTGRES = db._backend == "postgresql"


async def test_the_data_api_check_is_quiet_where_there_is_no_data_api(
    client: AsyncClient,
) -> None:
    body = (await client.get("/api/health")).json()

    assert body["data_api_exposed_tables"] == 0
    assert body["status"] == "ok"


def test_locking_down_a_store_without_api_roles_changes_nothing() -> None:
    sqlite = create_engine("sqlite://")
    with sqlite.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE ledger (id INTEGER)")

        assert lock_down(connection) == []
        assert reachable_tables(connection) == []


@pytest.fixture
def supabase_like() -> Iterator[tuple[Connection, tuple[str, str]]]:
    if not ON_POSTGRES:
        pytest.skip("the Data API roles are a Postgres concern")

    suffix = uuid.uuid4().hex[:8]
    roles = (f"anon_{suffix}", f"authenticated_{suffix}")
    engine = create_engine(active_target.sync_url)
    with engine.connect() as connection:
        for role in roles:
            connection.exec_driver_sql(f"CREATE ROLE {role} NOLOGIN")
            connection.exec_driver_sql(f"GRANT {role} TO current_user")
        schema = connection.execute(text("SELECT current_schema()")).scalar_one()
        grantees = ", ".join(roles)
        connection.exec_driver_sql(f"GRANT USAGE ON SCHEMA {schema} TO {grantees}")
        connection.exec_driver_sql(f"GRANT ALL ON ALL TABLES IN SCHEMA {schema} TO {grantees}")
        connection.exec_driver_sql(
            f"ALTER DEFAULT PRIVILEGES IN SCHEMA {schema} GRANT ALL ON TABLES TO {grantees}"
        )
        connection.commit()
        try:
            yield connection, roles
        finally:
            connection.rollback()
            for role in roles:
                connection.exec_driver_sql(f"DROP OWNED BY {role}")
                connection.exec_driver_sql(f"DROP ROLE {role}")
            connection.commit()
    engine.dispose()


def _as(connection: Connection, role: str, statement: str) -> None:
    with connection.begin_nested():
        connection.exec_driver_sql(f"SET ROLE {role}")
        connection.exec_driver_sql(statement)


def test_the_data_api_roles_lose_every_table_the_app_owns(supabase_like) -> None:
    connection, roles = supabase_like

    assert "datasets" in reachable_tables(connection, roles), "the grants were in place"

    changed = lock_down(connection, roles)
    connection.commit()

    assert "datasets" in changed
    assert reachable_tables(connection, roles) == []
    for role in roles:
        for statement in ("SELECT count(*) FROM datasets", "TRUNCATE forecast_runs CASCADE"):
            with pytest.raises(ProgrammingError, match="permission denied"):
                _as(connection, role, statement)

    assert connection.execute(text("SELECT count(*) FROM datasets")).scalar_one() >= 0
    assert lock_down(connection, roles) == [], "a second pass has nothing left to do"


def test_a_table_added_later_is_closed_to_the_data_api_roles(supabase_like) -> None:
    connection, roles = supabase_like
    lock_down(connection, roles)
    connection.exec_driver_sql("CREATE TABLE added_later (id integer)")

    assert reachable_tables(connection, roles) == []
    assert lock_down(connection, roles) == ["added_later"], "only its row security was missing"
    assert connection.execute(
        text("SELECT relrowsecurity FROM pg_class WHERE relname = 'added_later'")
    ).scalar_one()
    connection.exec_driver_sql("DROP TABLE added_later")
    connection.commit()
