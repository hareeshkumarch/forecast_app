from __future__ import annotations

import socket
import sys
import types

import httpx
import pytest
from pydantic import ValidationError as SettingsError

from app.connectors import network, rest
from app.connectors.cloud import SupabaseAdapter
from app.connectors.rest import RestApiAdapter
from app.connectors.sql import MySqlAdapter, PostgresAdapter, SqlServerAdapter
from app.core.config import Settings, settings
from app.core.errors import ConnectorError

ADDRESSES = {
    "api.vendor.example": "93.184.216.34",
    "cdn.vendor.example": "93.184.216.35",
    "warehouse.corp.example": "10.20.0.7",
    "metadata.example": "169.254.169.254",
    "db.abcdefgh.supabase.co": "52.1.2.3",
    "rebind.example": "10.99.0.1",
    "v6.vendor.example": "2606:2800:220:1:248:1893:25c8:1946",
}


@pytest.fixture(autouse=True)
def _dns_and_policy(monkeypatch):
    def resolve(host, *_args, **_kwargs):
        try:
            address = ADDRESSES.get(host) or str(network.ipaddress.ip_address(host))
        except ValueError as exc:
            raise socket.gaierror(f"unknown host {host}") from exc
        family = socket.AF_INET6 if ":" in address else socket.AF_INET
        return [(family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, 0))]

    monkeypatch.setattr(network.socket, "getaddrinfo", resolve)
    monkeypatch.setattr(settings, "connector_allow_private_hosts", False)
    monkeypatch.setattr(settings, "connector_private_hosts_raw", "")


class _Server:
    def __init__(self, routes: dict[str, httpx.Response]) -> None:
        self.routes = routes
        self.seen: list[tuple[str, str | None]] = []
        self.connected: list[tuple[str, str | None]] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        url = f"{request.url.scheme}://{request.headers['host']}{request.url.raw_path.decode()}"
        self.seen.append((url, request.headers.get("authorization")))
        self.connected.append((request.url.host, request.extensions.get("sni_hostname")))
        return self.routes[url]


@pytest.fixture
def server(monkeypatch):
    holder: dict[str, _Server] = {}
    real = httpx.Client

    def client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(holder["server"].handle)
        return real(*args, **kwargs)

    monkeypatch.setattr(rest.httpx, "Client", client)

    def install(routes: dict[str, httpx.Response]) -> _Server:
        holder["server"] = _Server(routes)
        return holder["server"]

    return install


def _rest(endpoint: str) -> RestApiAdapter:
    return RestApiAdapter({"endpoint": endpoint}, {"token": "secret-token"})


def _redirect(location: str) -> httpx.Response:
    return httpx.Response(302, headers={"location": location})


def test_the_token_goes_only_to_the_configured_origin(server) -> None:
    seen = server(
        {
            "https://api.vendor.example/v1/sales": _redirect("https://cdn.vendor.example/s"),
            "https://cdn.vendor.example/s": httpx.Response(200, json=[{"a": 1}]),
        }
    )

    outcome = _rest("https://api.vendor.example/v1/sales").test()

    assert outcome.ok, outcome.message
    assert seen.seen == [
        ("https://api.vendor.example/v1/sales", "Bearer secret-token"),
        ("https://cdn.vendor.example/s", None),
    ]


def test_a_same_origin_redirect_keeps_the_token(server) -> None:
    seen = server(
        {
            "https://api.vendor.example/v1/sales": _redirect("/v2/sales"),
            "https://api.vendor.example/v2/sales": httpx.Response(200, json=[{"a": 1}]),
        }
    )

    _rest("https://api.vendor.example/v1/sales").fetch(
        schema=None, table=None, query=None, limit=10
    )

    assert [auth for _, auth in seen.seen] == ["Bearer secret-token", "Bearer secret-token"]


def test_a_downgrade_to_plain_http_drops_the_token(server) -> None:
    seen = server(
        {
            "https://api.vendor.example/v1/sales": _redirect("http://api.vendor.example/v1/sales"),
            "http://api.vendor.example/v1/sales": httpx.Response(200, json=[{"a": 1}]),
        }
    )

    _rest("https://api.vendor.example/v1/sales").test()

    assert [auth for _, auth in seen.seen] == ["Bearer secret-token", None]


@pytest.mark.parametrize(
    "target",
    ["http://metadata.example/latest", "http://warehouse.corp.example/x", "http://127.0.0.1/"],
)
def test_a_redirect_into_a_refused_network_is_not_followed(server, target) -> None:
    seen = server({"https://api.vendor.example/v1/sales": _redirect(target)})

    outcome = _rest("https://api.vendor.example/v1/sales").test()

    assert not outcome.ok
    assert len(seen.seen) == 1


def test_credentials_in_an_endpoint_url_are_refused() -> None:
    with pytest.raises(ConnectorError, match="token field"):
        network.assert_public_url("https://user:pass@api.vendor.example/v1")


def test_discovery_and_import_apply_the_same_checks_as_a_test(server) -> None:
    seen = server({})
    adapter = _rest("http://warehouse.corp.example/v1/sales")

    assert not adapter.test().ok
    with pytest.raises(ConnectorError, match="private"):
        adapter.list_tables()
    with pytest.raises(ConnectorError, match="private"):
        adapter.fetch(schema=None, table=None, query=None, limit=10)
    assert seen.seen == []


def test_the_request_goes_to_the_address_that_was_vetted(server) -> None:
    seen = server({"https://api.vendor.example/v1/sales": httpx.Response(200, json=[{"a": 1}])})

    assert _rest("https://api.vendor.example/v1/sales").test().ok
    assert seen.connected == [("93.184.216.34", "api.vendor.example")]


def test_a_plain_http_ipv6_endpoint_is_pinned_without_sni(server) -> None:
    seen = server({"http://v6.vendor.example/v1": httpx.Response(200, json=[{"a": 1}])})

    assert _rest("http://v6.vendor.example/v1").test().ok
    assert seen.connected == [("2606:2800:220:1:248:1893:25c8:1946", None)]


def test_an_approved_private_host_is_reachable_by_name(server, monkeypatch) -> None:
    monkeypatch.setattr(settings, "connector_private_hosts_raw", "warehouse.corp.example")
    seen = server({"http://warehouse.corp.example/v1": httpx.Response(200, json=[{"a": 1}])})

    assert _rest("http://warehouse.corp.example/v1").test().ok
    assert len(seen.seen) == 1


class _Driver:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def connect(self, **kwargs):
        self.calls.append(kwargs)
        raise RuntimeError("stop before any I/O")


@pytest.fixture
def drivers(monkeypatch) -> dict[str, _Driver]:
    installed = {}
    for name in ("psycopg2", "pymysql", "pymssql"):
        driver = _Driver()
        module = types.ModuleType(name)
        module.connect = driver.connect  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, name, module)
        installed[name] = driver
    return installed


SQL_CREDENTIALS = {"username": "reader", "password": "pw"}


@pytest.mark.parametrize(
    ("adapter", "driver"),
    [(PostgresAdapter, "psycopg2"), (MySqlAdapter, "pymysql"), (SqlServerAdapter, "pymssql")],
)
@pytest.mark.parametrize("host", ["warehouse.corp.example", "metadata.example", "localhost"])
def test_every_sql_connector_refuses_before_connecting(drivers, adapter, driver, host) -> None:
    connector = adapter({"host": host, "database": "d"}, SQL_CREDENTIALS)

    outcome = connector.test()

    assert not outcome.ok
    with pytest.raises(ConnectorError):
        connector.list_tables()
    with pytest.raises(ConnectorError):
        connector.fetch(schema=None, table="t", query=None, limit=1)
    assert drivers[driver].calls == []


def test_postgres_connects_to_the_address_that_was_vetted(drivers) -> None:
    PostgresAdapter({"host": "api.vendor.example", "database": "d"}, SQL_CREDENTIALS).test()

    (call,) = drivers["psycopg2"].calls
    assert call["host"] == "api.vendor.example"
    assert call["hostaddr"] == "93.184.216.34"


def test_mysql_and_sql_server_connect_to_the_address_that_was_vetted(drivers) -> None:
    MySqlAdapter({"host": "api.vendor.example", "database": "d"}, SQL_CREDENTIALS).test()
    SqlServerAdapter({"host": "api.vendor.example", "database": "d"}, SQL_CREDENTIALS).test()

    (mysql,) = drivers["pymysql"].calls
    (sqlserver,) = drivers["pymssql"].calls
    assert mysql["host"] == "93.184.216.34"
    assert sqlserver["server"] == "93.184.216.34"


def test_supabase_applies_the_same_checks(drivers) -> None:
    SupabaseAdapter({"project_ref": "abcdefgh"}, {"password": "pw"}).test()
    (call,) = drivers["psycopg2"].calls
    assert call["hostaddr"] == "52.1.2.3"

    refused = SupabaseAdapter(
        {"project_ref": "abcdefgh", "host": "metadata.example"}, {"password": "pw"}
    ).test()
    assert not refused.ok
    assert "link-local" in refused.message
    assert len(drivers["psycopg2"].calls) == 1


async def _saved(client, **config) -> str:
    response = await client.post(
        "/api/connectors",
        json={
            "name": "warehouse",
            "type": "postgresql",
            "config": {"host": "api.vendor.example", "database": "sales", **config},
            "credentials": SQL_CREDENTIALS,
        },
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def test_moving_a_saved_connector_needs_its_credentials_again(client) -> None:
    connector_id = await _saved(client)

    moved = await client.patch(
        f"/api/connectors/{connector_id}",
        json={"config": {"host": "cdn.vendor.example", "database": "sales"}},
    )
    assert moved.status_code == 422, moved.text
    assert "host" in moved.json()["error"]["message"]

    detail = (await client.get(f"/api/connectors/{connector_id}")).json()
    assert detail["config"]["host"] == "api.vendor.example"

    reentered = await client.patch(
        f"/api/connectors/{connector_id}",
        json={
            "config": {"host": "cdn.vendor.example", "database": "sales"},
            "credentials": SQL_CREDENTIALS,
        },
    )
    assert reentered.status_code == 200, reentered.text
    assert reentered.json()["config"]["host"] == "cdn.vendor.example"


async def test_edits_that_keep_the_destination_need_nothing_new(client) -> None:
    connector_id = await _saved(client)

    renamed = await client.patch(
        f"/api/connectors/{connector_id}",
        json={
            "name": "renamed",
            "config": {"host": "api.vendor.example", "database": "sales", "ssl": True},
        },
    )

    assert renamed.status_code == 200, renamed.text


async def test_testing_a_saved_supabase_connector_cannot_change_its_project(client) -> None:
    created = await client.post(
        "/api/connectors",
        json={
            "name": "supa",
            "type": "supabase",
            "credentials": {"project_ref": "abcdefgh", "password": "pw"},
        },
    )
    assert created.status_code == 201, created.text

    response = await client.post(
        "/api/connectors/test",
        json={
            "connector_id": created.json()["id"],
            "type": "supabase",
            "credentials": {"project_ref": "someoneelse"},
        },
    )

    assert response.status_code == 422, response.text
    assert "project_ref" in response.json()["error"]["message"]


def test_production_refuses_a_blanket_private_network_exception() -> None:
    base = {
        "APP_ENV": "production",
        "credential_secret_key": "x" * 40,
        "database_fallback_enabled": False,
        "cors_origins_raw": "https://example.com",
        "supabase_url": "https://abcdefgh.supabase.co",
        "auth_enabled": True,
    }

    with pytest.raises(SettingsError, match="CONNECTOR_PRIVATE_HOSTS"):
        Settings(**base, CONNECTOR_ALLOW_PRIVATE_HOSTS=True)

    approved = Settings(**base, CONNECTOR_PRIVATE_HOSTS="warehouse.corp.example, 10.20.0.0/16")
    names, networks = approved.connector_private_hosts
    assert names == {"warehouse.corp.example"}
    assert [str(network) for network in networks] == ["10.20.0.0/16"]
