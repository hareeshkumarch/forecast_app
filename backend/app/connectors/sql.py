from __future__ import annotations

import re
import time
from typing import Any

import polars as pl

from app.connectors.base import ConnectorAdapter, FormField, TableInfo, TestOutcome
from app.connectors.network import assert_reachable
from app.core.errors import ConnectorError
from app.core.logging import get_logger
from app.models.enums import ConnectorStatus, ConnectorType

logger = get_logger(__name__)


SYSTEM_SCHEMAS = {
    "information_schema",
    "pg_catalog",
    "pg_toast",
    "mysql",
    "performance_schema",
    "sys",
    "INFORMATION_SCHEMA",
}

_SQL_FORM: tuple[FormField, ...] = (
    FormField("host", "Host", placeholder="db.internal.example.com"),
    FormField("port", "Port", required=False, kind="number"),
    FormField("database", "Database", placeholder="analytics"),
    FormField("username", "Username", secret=True, placeholder="analytics_reader"),
    FormField("password", "Password", secret=True, kind="password"),
    FormField("ssl", "Require SSL", required=False, kind="checkbox"),
)


class SqlAdapter(ConnectorAdapter):
    supports_import = True
    supports_cursor_paging = True
    form_fields = _SQL_FORM
    version_query = "SELECT version()"
    quote_char = '"'

    def _connect(self) -> Any:
        raise NotImplementedError

    def _port(self) -> int:
        configured = self.config.get("port")
        if isinstance(configured, int | float | str) and str(configured).strip():
            try:
                return int(configured)
            except ValueError:
                pass
        return self.default_port or 0

    def _quote(self, identifier: str) -> str:
        q = self.quote_char
        closing = {"[": "]"}.get(q, q)
        return f"{q}{identifier.replace(closing, closing * 2)}{closing}"

    def test(self) -> TestOutcome:
        if self._missing_required():
            return self._not_configured()

        started = time.perf_counter()
        try:
            connection = self._connect()
        except Exception as exc:
            return TestOutcome(
                ok=False,
                status=ConnectorStatus.ERROR,
                message=_friendly_error(exc, self.display_name),
                latency_ms=self._timed(started),
            )

        try:
            cursor = connection.cursor()
            cursor.execute(self.version_query)
            row = cursor.fetchone()
            version = str(row[0]) if row else None
            cursor.close()
        except Exception as exc:
            return TestOutcome(
                ok=False,
                status=ConnectorStatus.ERROR,
                message=f"Connected, but the version query failed: {exc}",
                latency_ms=self._timed(started),
            )
        finally:
            _close_quietly(connection)

        return TestOutcome(
            ok=True,
            status=ConnectorStatus.CONNECTED,
            message=f"Connected to {self.display_name} successfully.",
            latency_ms=self._timed(started),
            server_version=(version or "")[:200] or None,
        )

    def list_tables(self) -> list[TableInfo]:
        connection = self._open_or_raise()
        try:
            cursor = connection.cursor()
            cursor.execute(
                """
                SELECT table_schema, table_name, column_name, data_type, is_nullable
                FROM information_schema.columns
                ORDER BY table_schema, table_name, ordinal_position
                """
            )
            rows = cursor.fetchall()
            cursor.close()
        except Exception as exc:
            raise ConnectorError(f"Could not list tables: {exc}") from exc
        finally:
            _close_quietly(connection)

        tables: dict[tuple[str, str], TableInfo] = {}
        for schema, table, column, data_type, nullable in rows:
            if schema in SYSTEM_SCHEMAS:
                continue
            key = (str(schema), str(table))
            info = tables.setdefault(key, TableInfo(schema_name=key[0], table_name=key[1]))
            info.columns.append((str(column), str(data_type), str(nullable).upper() == "YES"))

        return sorted(tables.values(), key=lambda t: (t.schema_name, t.table_name))

    def fetch(
        self, *, schema: str | None, table: str | None, query: str | None, limit: int
    ) -> pl.DataFrame:
        sql = f"SELECT * FROM {self._source(schema, table, query)} {self._limit_clause(limit)}"
        return self._select(sql, ())

    def fetch_after(
        self,
        *,
        schema: str | None,
        table: str | None,
        query: str | None,
        limit: int,
        cursor_column: str,
        after: str | None,
    ) -> pl.DataFrame:
        source = self._source(schema, table, query)
        column = self._quote(cursor_column)
        if after is None:
            sql = f"SELECT * FROM {source} {self._ordered_limit_clause(column, limit)}"
            return self._select(sql, (), allow_empty=True)

        escaped = f"SELECT * FROM {source} WHERE {column} > ".replace("%", "%%")
        sql = f"{escaped}%s {self._ordered_limit_clause(column, limit).replace('%', '%%')}"
        return self._select(sql, (after,), allow_empty=True)

    def _source(self, schema: str | None, table: str | None, query: str | None) -> str:
        if not query and not table:
            raise ConnectorError("Provide either a table name or a SQL query to import.")
        if query:
            _reject_non_select(query)
            return f"({query.rstrip(';')}) AS import_subquery"
        if schema:
            return f"{self._quote(schema)}.{self._quote(table)}"  # type: ignore[arg-type]
        return self._quote(table)  # type: ignore[arg-type]

    def _select(
        self, sql: str, params: tuple[object, ...], *, allow_empty: bool = False
    ) -> pl.DataFrame:
        connection = self._open_or_raise()
        try:
            cursor = connection.cursor()
            if params:
                cursor.execute(sql, params)
            else:
                cursor.execute(sql)
            columns = [description[0] for description in cursor.description]
            rows = cursor.fetchall()
            cursor.close()
        except Exception as exc:
            raise ConnectorError(f"Import query failed: {exc}") from exc
        finally:
            _close_quietly(connection)

        if not rows:
            if allow_empty:
                return pl.DataFrame({column: [] for column in columns})
            raise ConnectorError("The import query returned no rows.")

        return pl.DataFrame(
            [dict(zip(columns, row, strict=True)) for row in rows],
            infer_schema_length=None,
        )

    def _limit_clause(self, limit: int) -> str:
        return f"LIMIT {int(limit)}"

    def _ordered_limit_clause(self, column: str, limit: int) -> str:
        return f"ORDER BY {column} {self._limit_clause(limit)}"

    def _open_or_raise(self) -> Any:
        try:
            return self._connect()
        except Exception as exc:
            raise ConnectorError(_friendly_error(exc, self.display_name)) from exc


class PostgresAdapter(SqlAdapter):
    type = ConnectorType.POSTGRESQL
    display_name = "PostgreSQL"
    default_port = 5432

    def _connect(self) -> Any:
        address = assert_reachable(str(self.config.get("host") or ""))
        import psycopg2

        return psycopg2.connect(
            host=str(self.config.get("host")),
            hostaddr=address,
            port=self._port(),
            dbname=str(self.config.get("database") or "postgres"),
            user=self.credentials.get("username"),
            password=self.credentials.get("password"),
            connect_timeout=8,
            sslmode="require" if self.config.get("ssl") else "prefer",
        )


class MySqlAdapter(SqlAdapter):
    type = ConnectorType.MYSQL
    display_name = "MySQL"
    default_port = 3306
    quote_char = "`"
    version_query = "SELECT VERSION()"

    def _connect(self) -> Any:
        assert_reachable(str(self.config.get("host") or ""))
        import pymysql

        return pymysql.connect(
            host=str(self.config.get("host")),
            port=self._port(),
            database=str(self.config.get("database") or ""),
            user=self.credentials.get("username"),
            password=self.credentials.get("password", ""),
            connect_timeout=8,
            ssl={"ssl": {}} if self.config.get("ssl") else None,
        )


class SqlServerAdapter(SqlAdapter):
    type = ConnectorType.SQLSERVER
    display_name = "SQL Server"
    default_port = 1433
    quote_char = "["
    version_query = "SELECT @@VERSION"

    def _connect(self) -> Any:
        assert_reachable(str(self.config.get("host") or ""))
        import pymssql

        return pymssql.connect(
            server=str(self.config.get("host")),
            port=str(self.config.get("port") or self.default_port),
            database=str(self.config.get("database") or ""),
            user=self.credentials.get("username"),
            password=self.credentials.get("password"),
            login_timeout=8,
            timeout=30,
        )

    def _limit_clause(self, limit: int) -> str:
        return f"ORDER BY (SELECT NULL) OFFSET 0 ROWS FETCH NEXT {int(limit)} ROWS ONLY"

    def _ordered_limit_clause(self, column: str, limit: int) -> str:
        return f"ORDER BY {column} OFFSET 0 ROWS FETCH NEXT {int(limit)} ROWS ONLY"


_DOLLAR_QUOTED = re.compile(r"\$(\w*)\$.*?\$\1\$", re.DOTALL)

_QUOTED_OR_COMMENT = re.compile(
    r"'(?:[^'\\]|\\.|'')*'"
    r"|\"(?:[^\"\\]|\\.|\"\")*\""
    r"|`(?:[^`\\]|\\.|``)*`"
    r"|--[^\n]*"
    r"|\#[^\n]*",
    re.DOTALL,
)


_ROW_LOCK = re.compile(r"\bfor\s+(?:no\s+key\s+)?(?:update|share|key\s+share)\b")

_WRITE_STATEMENT = re.compile(
    r"\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|call|merge|into)\b"
)


def _strip_block_comments(lowered: str) -> str:
    out: list[str] = []
    depth = 0
    i = 0
    n = len(lowered)
    while i < n:
        if lowered.startswith("/*", i):
            if lowered.startswith("/*!", i):
                raise ConnectorError("An executable comment is not allowed in an import query.")
            depth += 1
            if depth > 1:
                raise ConnectorError("A nested comment is not allowed in an import query.")
            i += 2
            continue
        if lowered.startswith("*/", i) and depth:
            depth -= 1
            out.append(" ")
            i += 2
            continue
        if not depth:
            out.append(lowered[i])
        i += 1

    if depth:
        raise ConnectorError("An unterminated comment is not allowed in an import query.")
    return "".join(out)


def _strip_literals(lowered: str) -> str:
    bare = _strip_block_comments(_DOLLAR_QUOTED.sub(" ", lowered))
    return _QUOTED_OR_COMMENT.sub(" ", bare)


def _reject_non_select(query: str) -> None:
    normalised = query.strip().rstrip(";").lstrip("(").lstrip()
    lowered = normalised.lower()

    if not lowered.startswith(("select", "with")):
        raise ConnectorError("Only SELECT (or WITH ... SELECT) queries can be imported.")

    bare = _strip_literals(lowered)

    if "'" in bare or '"' in bare or "`" in bare:
        raise ConnectorError("An unbalanced quote is not allowed in an import query.")

    if ";" in bare:
        raise ConnectorError("Multiple statements are not allowed in an import query.")

    bare = _ROW_LOCK.sub(" ", bare)

    found = _WRITE_STATEMENT.search(bare)
    if found is not None:
        raise ConnectorError(
            f"The query contains '{found.group(1)}', which is not allowed on an import."
        )


def _friendly_error(exc: Exception, display_name: str) -> str:
    text = str(exc).strip() or type(exc).__name__
    lowered = text.lower()

    if "timed out" in lowered or "timeout" in lowered:
        return f"Timed out connecting to {display_name}. Check the host, port and firewall rules."
    if "authentication" in lowered or "password" in lowered or "access denied" in lowered:
        return f"{display_name} rejected the credentials. Check the username and password."
    if (
        "could not translate host" in lowered
        or "unknown host" in lowered
        or "getaddrinfo" in lowered
    ):
        return f"The host could not be resolved. Check the hostname for {display_name}."
    if "does not exist" in lowered and "database" in lowered:
        return "The specified database does not exist on that server."
    if "connection refused" in lowered:
        return f"Connection refused. Is {display_name} listening on that host and port?"

    return f"{display_name} connection failed: {text[:300]}"


def _close_quietly(connection: Any) -> None:
    try:
        connection.close()
    except Exception:
        logger.debug("Error closing connection", exc_info=True)
