from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

DATASOURCE_UID = "forecast-hub-postgres"
FOLDER_UID = "forecast-hub"
DASHBOARDS = Path(__file__).resolve().parent / "dashboards"


class GrafanaError(Exception):
    pass


def call(method: str, path: str, body: dict | None = None) -> dict | None:
    request = urllib.request.Request(
        f"{os.environ['GRAFANA_URL'].rstrip('/')}{path}",
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={
            "Authorization": f"Bearer {os.environ['GRAFANA_TOKEN']}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        detail = error.read().decode(errors="replace")[:300]
        raise GrafanaError(f"{method} {path} answered {error.code}: {detail}") from error


def datasource() -> None:
    host, user, password = (
        os.environ.get(name, "").strip()
        for name in ("GRAFANA_PG_HOST", "GRAFANA_PG_USER", "GRAFANA_PG_PASSWORD")
    )
    if not host:
        print("Database connection: skipped (GRAFANA_PG_HOST is not set).")
        return
    if not (user and password):
        raise GrafanaError(
            "Set GRAFANA_PG_USER and GRAFANA_PG_PASSWORD along with GRAFANA_PG_HOST."
        )

    settings = {
        "uid": DATASOURCE_UID,
        "name": "Forecast Hub database",
        "type": "grafana-postgresql-datasource",
        "access": "proxy",
        "url": host,
        "user": user,
        "jsonData": {
            "database": os.environ.get("GRAFANA_PG_DATABASE", "postgres"),
            "sslmode": "require",
            "postgresVersion": 1500,
            "maxOpenConns": 2,
            "maxIdleConns": 1,
            "connMaxLifetime": 14400,
        },
        "secureJsonData": {"password": password},
    }
    if call("GET", f"/api/datasources/uid/{DATASOURCE_UID}") is None:
        call("POST", "/api/datasources", settings)
        print("Database connection: created.")
    else:
        call("PUT", f"/api/datasources/uid/{DATASOURCE_UID}", settings)
        print("Database connection: updated.")


def folder() -> None:
    if call("GET", f"/api/folders/{FOLDER_UID}") is None:
        call("POST", "/api/folders", {"uid": FOLDER_UID, "title": "Forecast Hub"})


def dashboards() -> list[str]:
    links = []
    for path in sorted(DASHBOARDS.glob("*.json")):
        saved = call(
            "POST",
            "/api/dashboards/db",
            {
                "dashboard": json.loads(path.read_text()),
                "folderUid": FOLDER_UID,
                "overwrite": True,
                "message": "Loaded by deploy/grafana/provision.py",
            },
        )
        links.append(f"{os.environ['GRAFANA_URL'].rstrip('/')}{(saved or {}).get('url', '')}")
    return links


def main() -> int:
    missing = [name for name in ("GRAFANA_URL", "GRAFANA_TOKEN") if not os.environ.get(name)]
    if missing:
        print(f"Set {' and '.join(missing)} first. See Monitoring in deploy/aws/runbook.md.")
        return 2
    try:
        datasource()
        folder()
        links = dashboards()
    except (GrafanaError, urllib.error.URLError) as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    for link in links:
        print(f"Dashboard: {link}")
    print(
        "Put that link in NEXT_PUBLIC_GRAFANA_URL where the frontend is built, so admins get the button."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
