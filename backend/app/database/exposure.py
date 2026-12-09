from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import Connection, text

DATA_API_ROLES = ("anon", "authenticated")

_PRESENT = text("SELECT rolname FROM pg_roles WHERE rolname = ANY(:roles) ORDER BY rolname")

_OWNED = text(
    """
    SELECT c.relname, c.relkind, c.relrowsecurity
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = current_schema()
      AND c.relkind IN ('r', 'p', 'S')
      AND c.relowner = (SELECT oid FROM pg_roles WHERE rolname = current_user)
    ORDER BY c.relname
    """
)

_REACHABLE = text(
    """
    SELECT DISTINCT c.relname
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    JOIN pg_roles r ON r.rolname = ANY(:roles)
    WHERE n.nspname = current_schema()
      AND c.relkind IN ('r', 'p', 'S')
      AND c.relowner = (SELECT oid FROM pg_roles WHERE rolname = current_user)
      AND CASE c.relkind
        WHEN 'S' THEN has_sequence_privilege(r.oid, c.oid, 'USAGE, SELECT, UPDATE')
        ELSE has_any_column_privilege(r.oid, c.oid, 'SELECT, INSERT, UPDATE, REFERENCES')
          OR has_table_privilege(r.oid, c.oid, 'DELETE, TRUNCATE, TRIGGER')
      END
    ORDER BY c.relname
    """
)


def _present(connection: Connection, roles: Sequence[str]) -> list[str]:
    if connection.dialect.name != "postgresql":
        return []
    return list(connection.execute(_PRESENT, {"roles": list(roles)}).scalars())


def reachable_tables(connection: Connection, roles: Sequence[str] = DATA_API_ROLES) -> list[str]:
    present = _present(connection, roles)
    if not present:
        return []
    return list(connection.execute(_REACHABLE, {"roles": present}).scalars())


def lock_down(connection: Connection, roles: Sequence[str] = DATA_API_ROLES) -> list[str]:
    present = _present(connection, roles)
    if not present:
        return []

    quote = connection.dialect.identifier_preparer.quote
    schema = quote(connection.execute(text("SELECT current_schema()")).scalar_one())
    grantees = ", ".join([*(quote(role) for role in present), "PUBLIC"])
    reachable = set(connection.execute(_REACHABLE, {"roles": present}).scalars())

    changed: list[str] = []
    for name, kind, protected in connection.execute(_OWNED).all():
        target = f"{schema}.{quote(name)}"
        exposed = name in reachable
        unguarded = kind != "S" and not protected
        if exposed:
            noun = "SEQUENCE" if kind == "S" else "TABLE"
            connection.exec_driver_sql(f"REVOKE ALL ON {noun} {target} FROM {grantees}")
        if unguarded:
            connection.exec_driver_sql(f"ALTER TABLE {target} ENABLE ROW LEVEL SECURITY")
        if exposed or unguarded:
            changed.append(name)

    for role in present:
        for objects in ("TABLES", "SEQUENCES", "FUNCTIONS"):
            connection.exec_driver_sql(
                f"ALTER DEFAULT PRIVILEGES IN SCHEMA {schema} "
                f"REVOKE ALL ON {objects} FROM {quote(role)}"
            )
    return changed
