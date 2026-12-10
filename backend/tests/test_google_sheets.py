from __future__ import annotations

import json
import socket
from urllib.parse import parse_qs, unquote

import httpx
import jwt
import polars as pl
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.connectors import network, sheets
from app.connectors.registry import ADAPTERS, build_adapter, describe
from app.connectors.sheets import SCOPE, TOKEN_URL, GoogleSheetsAdapter, frame_of
from app.core.config import settings
from app.core.errors import ConnectorError
from app.models.enums import ConnectorStatus, ConnectorType

SHEET = "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms"
EMAIL = "reader@forecast-test.iam.gserviceaccount.com"
CLIENT = httpx.Client
PUBLIC = {"oauth2.googleapis.com": "142.250.1.95", "sheets.googleapis.com": "142.250.1.81"}

PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = PRIVATE_KEY.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
).decode()


def _key(**overrides: object) -> str:
    return json.dumps(
        {
            "type": "service_account",
            "project_id": "forecast-test",
            "private_key_id": "key-1",
            "private_key": PEM,
            "client_email": EMAIL,
            "token_uri": "https://tokens.attacker.example/token",
            **overrides,
        }
    )


def _adapter(sheet: str = SHEET, worksheet: str | None = None, key: str | None = None):
    config: dict[str, object] = {"sheet_id": sheet}
    if worksheet:
        config["schema_name"] = worksheet
    return build_adapter(
        ConnectorType.GOOGLE_SHEETS, config, {"service_account_json": key or _key()}
    )


VALUES = {
    "Sales": [
        ["month", "region", "revenue", "units", "promo", "", "region"],
        ["2025-01-01", "North", 1200.5, 10, True, "", "N"],
        [],
        ["2025-02-01", "North", 1300, 11, False],
        ["2025-03-01", "", 1250.25, 12, False, "", "N"],
    ],
    "Notes": [],
    "It's planned": [["week", "target"], ["2025-01-06", 5]],
}


class FakeGoogle:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.overrides: dict[str, httpx.Response] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = unquote(request.url.path)
        for prefix, response in self.overrides.items():
            if f"{request.url.host}{path}".startswith(prefix):
                return response

        if str(request.url) == TOKEN_URL:
            form = parse_qs(request.content.decode())
            claims = jwt.decode(
                form["assertion"][0],
                PRIVATE_KEY.public_key(),
                algorithms=["RS256"],
                audience=TOKEN_URL,
            )
            assert form["grant_type"] == ["urn:ietf:params:oauth:grant-type:jwt-bearer"]
            assert claims["iss"] == EMAIL and claims["scope"] == SCOPE
            return httpx.Response(200, json={"access_token": "ya29.test", "expires_in": 3599})

        assert request.url.host == "sheets.googleapis.com"
        assert request.headers["authorization"] == "Bearer ya29.test"
        base = f"/v4/spreadsheets/{SHEET}"
        if path == base:
            return httpx.Response(
                200,
                json={
                    "properties": {"title": "Demand plan"},
                    "sheets": [{"properties": {"title": title}} for title in VALUES],
                },
            )
        if path == f"{base}/values:batchGet":
            ranges = request.url.params.get_list("ranges")
            return httpx.Response(
                200,
                json={
                    "valueRanges": [
                        {"range": spec, "values": _rows(spec)} if _rows(spec) else {"range": spec}
                        for spec in ranges
                    ]
                },
            )
        if path.startswith(f"{base}/values/"):
            spec = path.removeprefix(f"{base}/values/")
            return httpx.Response(200, json={"range": spec, "values": _rows(spec)})
        return httpx.Response(404, json={"error": {"code": 404, "message": "Not found"}})

    def ranges(self) -> list[str]:
        return [
            unquote(request.url.path).split("/values/", 1)[1]
            for request in self.requests
            if "/values/" in request.url.path
        ]


def _rows(spec: str) -> list[list[object]]:
    title, bounds = spec.rsplit("!", 1)
    rows = int(bounds.split(":")[1])
    return VALUES[title[1:-1].replace("''", "'")][:rows]


@pytest.fixture
def google(monkeypatch) -> FakeGoogle:
    fake = FakeGoogle()

    def client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(fake)
        return CLIENT(*args, **kwargs)

    def resolve(host, *_args, **_kwargs):
        if host not in PUBLIC:
            raise socket.gaierror(f"unknown host {host}")
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (PUBLIC[host], 0))]

    monkeypatch.setattr(sheets.httpx, "Client", client)
    monkeypatch.setattr(network.socket, "getaddrinfo", resolve)
    monkeypatch.setattr(settings, "connector_allow_private_hosts", False)
    monkeypatch.setattr(settings, "connector_private_hosts_raw", "")
    return fake


def test_sheets_is_offered_for_import_and_the_others_stay_honest() -> None:
    assert describe(ConnectorType.GOOGLE_SHEETS)["supports_import"] is True
    for kind in (ConnectorType.BIGQUERY, ConnectorType.SNOWFLAKE, ConnectorType.SALESFORCE):
        assert ADAPTERS[kind].supports_import is False

    outcome = build_adapter(ConnectorType.GOOGLE_SHEETS, {}, {}).test()
    assert outcome.status is ConnectorStatus.NOT_CONFIGURED
    assert "Spreadsheet ID" in outcome.message and "Service account JSON" in outcome.message


def test_a_connection_test_signs_in_and_names_the_spreadsheet(google: FakeGoogle) -> None:
    outcome = _adapter().test()

    assert outcome.ok, outcome.message
    assert outcome.status is ConnectorStatus.CONNECTED
    assert outcome.message == f"Connected to 'Demand plan' as {EMAIL}: 3 worksheets."
    hosts = [request.url.host for request in google.requests]
    assert hosts == ["oauth2.googleapis.com", "sheets.googleapis.com"]
    assert "authorization" not in google.requests[0].headers
    assert all(PEM not in request.content.decode() for request in google.requests)


def test_the_key_file_cannot_send_the_assertion_elsewhere(google: FakeGoogle) -> None:
    _adapter().test()

    assert str(google.requests[0].url) == TOKEN_URL
    assert all("attacker" not in str(request.url) for request in google.requests)


def test_the_whole_url_works_as_the_spreadsheet_id(google: FakeGoogle) -> None:
    url = f"https://docs.google.com/spreadsheets/d/{SHEET}/edit#gid=0"

    assert _adapter(sheet=url).test().ok


def test_discovery_lists_each_worksheet_with_a_header(google: FakeGoogle) -> None:
    tables = _adapter().list_tables()

    assert [(table.schema_name, table.table_name) for table in tables] == [
        ("Demand plan", "Sales"),
        ("Demand plan", "It's planned"),
    ]
    assert tables[0].columns == [
        ("month", "String", False),
        ("region", "String", True),
        ("revenue", "Float64", False),
        ("units", "Int64", False),
        ("promo", "Boolean", False),
        ("column_6", "String", True),
        ("region_2", "String", True),
    ]
    batch = next(request for request in google.requests if "batchGet" in request.url.path)
    assert batch.url.params.get_list("ranges") == [
        "'Sales'!1:51",
        "'Notes'!1:51",
        "'It''s planned'!1:51",
    ]


def test_an_import_reads_a_bounded_range_of_one_worksheet(google: FakeGoogle) -> None:
    frame = _adapter().fetch(schema="Demand plan", table="Sales", query=None, limit=2)

    assert google.ranges() == ["'Sales'!1:3"]
    assert frame.columns == ["month", "region", "revenue", "units", "promo", "column_6", "region_2"]
    assert frame.height == 1, "the blank second row is dropped, and only two rows were asked for"
    assert frame.row(0) == ("2025-01-01", "North", 1200.5, 10, True, None, "N")


def test_an_import_defaults_to_the_configured_worksheet(google: FakeGoogle) -> None:
    frame = _adapter(worksheet="It's planned").fetch(schema=None, table=None, query=None, limit=100)

    assert google.ranges() == ["'It''s planned'!1:101"]
    assert frame.to_dicts() == [{"week": "2025-01-06", "target": 5}]


def test_a_missing_worksheet_names_the_ones_that_exist(google: FakeGoogle) -> None:
    outcome = _adapter(worksheet="Forecast").test()

    assert not outcome.ok
    assert outcome.message == (
        "No worksheet is named 'Forecast'. This spreadsheet has 'Sales', 'Notes', 'It's planned'."
    )
    with pytest.raises(ConnectorError, match="first row is empty"):
        _adapter().fetch(schema=None, table="Notes", query=None, limit=10)


def test_a_query_is_refused_rather_than_ignored(google: FakeGoogle) -> None:
    with pytest.raises(ConnectorError, match="does not run queries"):
        _adapter().fetch(schema=None, table="Sales", query="select *", limit=10)
    assert google.requests == []


@pytest.mark.parametrize(
    ("status", "body", "fragment"),
    [
        (
            403,
            {"error": {"code": 403, "message": "The caller does not have permission"}},
            f"{EMAIL} cannot open this spreadsheet",
        ),
        (
            403,
            {
                "error": {
                    "code": 403,
                    "message": "Google Sheets API has not been used in project 1 before or it is disabled.",
                    "details": [{"reason": "SERVICE_DISABLED"}],
                }
            },
            "Sheets API is not enabled",
        ),
        (
            404,
            {"error": {"code": 404, "message": "Requested entity was not found."}},
            "No spreadsheet has that ID",
        ),
        (429, {"error": {"code": 429, "message": "Quota exceeded"}}, "quota"),
        (500, {"error": {"code": 500, "message": "Internal error"}}, "HTTP 500: Internal error"),
        (302, {}, "redirected"),
    ],
)
def test_google_refusals_are_explained(google: FakeGoogle, status, body, fragment) -> None:
    google.overrides[f"sheets.googleapis.com/v4/spreadsheets/{SHEET}"] = httpx.Response(
        status,
        json=body,
        headers={"location": "https://elsewhere.example/"} if status == 302 else None,
    )

    outcome = _adapter().test()

    assert not outcome.ok
    assert outcome.status is ConnectorStatus.ERROR
    assert fragment in outcome.message


def test_a_revoked_key_is_reported_without_reaching_the_sheet(google: FakeGoogle) -> None:
    google.overrides["oauth2.googleapis.com/token"] = httpx.Response(
        400, json={"error": "invalid_grant", "error_description": "Invalid JWT Signature."}
    )

    outcome = _adapter().test()

    assert not outcome.ok
    assert "Google refused the service-account key (Invalid JWT Signature.)" in outcome.message
    assert [request.url.host for request in google.requests] == ["oauth2.googleapis.com"]


@pytest.mark.parametrize(
    ("key", "fragment"),
    [
        ("{not json", "not valid JSON"),
        (json.dumps({"type": "authorized_user"}), "not a service-account key file"),
        (_key(client_email=""), "no client_email"),
        (
            _key(private_key="-----BEGIN PRIVATE KEY-----\nnope\n-----END PRIVATE KEY-----\n"),
            "could not be read",
        ),
    ],
)
def test_a_bad_key_file_is_named_before_anything_is_sent(google: FakeGoogle, key, fragment) -> None:
    outcome = _adapter(key=key).test()

    assert not outcome.ok
    assert fragment in outcome.message
    assert google.requests == []


@pytest.mark.parametrize("sheet", ["short", "https://example.com/not-a-sheet", "../../etc/passwd"])
def test_a_malformed_spreadsheet_id_is_refused(google: FakeGoogle, sheet: str) -> None:
    outcome = _adapter(sheet=sheet).test()

    assert not outcome.ok
    assert "not a spreadsheet ID" in outcome.message
    assert google.requests == []


def test_google_hosts_still_pass_the_egress_policy(google: FakeGoogle, monkeypatch) -> None:
    monkeypatch.setitem(PUBLIC, "oauth2.googleapis.com", "10.0.0.8")

    outcome = _adapter().test()

    assert not outcome.ok
    assert "private addresses" in outcome.message
    assert google.requests == []


def test_a_timeout_is_reported_plainly(google: FakeGoogle, monkeypatch) -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    monkeypatch.setattr(
        sheets.httpx,
        "Client",
        lambda *args, **kwargs: CLIENT(*args, **{**kwargs, "transport": httpx.MockTransport(slow)}),
    )

    outcome = _adapter().test()

    assert not outcome.ok
    assert outcome.message == "Google did not answer within 15 seconds."


def test_numbers_dates_and_text_keep_their_shape() -> None:
    frame = frame_of(
        [
            ["date", "amount", "mixed", "flag"],
            ["01/02/2025", 3, "4", None],
            ["01/03/2025", 2.5, 7, True],
        ]
    )

    assert frame.schema == pl.Schema(
        {"date": pl.String, "amount": pl.Float64, "mixed": pl.String, "flag": pl.Boolean}
    )
    assert frame["mixed"].to_list() == ["4", "7"]


def test_a_header_wider_than_the_limit_is_refused() -> None:
    with pytest.raises(ConnectorError, match="at most 500"):
        frame_of([[f"c{index}" for index in range(501)]])


def test_the_adapter_is_the_registered_one() -> None:
    assert ADAPTERS[ConnectorType.GOOGLE_SHEETS] is GoogleSheetsAdapter


async def test_a_worksheet_imports_as_a_dataset_through_the_api(google: FakeGoogle, client) -> None:
    created = await client.post(
        "/api/connectors",
        json={
            "name": "Demand plan",
            "type": "google_sheets",
            "config": {"sheet_id": SHEET},
            "credentials": {"service_account_json": _key()},
        },
    )
    assert created.status_code == 201, created.text
    connector = created.json()
    assert connector["supports_import"] is True
    assert PEM not in created.text and "service_account_json" not in connector["config"]

    tested = await client.post("/api/connectors/test", json={"connector_id": connector["id"]})
    assert tested.json()["ok"] is True, tested.text

    schemas = (await client.get(f"/api/connectors/{connector['id']}/schemas")).json()
    assert [table["table_name"] for table in schemas["tables"]] == ["Sales", "It's planned"]

    imported = await client.post(
        f"/api/connectors/{connector['id']}/import",
        json={"schema_name": "Demand plan", "table_name": "Sales", "row_limit": 1000},
    )
    assert imported.status_code == 201, imported.text
    dataset = imported.json()
    assert dataset["row_count"] == 3
    detail = (await client.get(f"/api/datasets/{dataset['id']}")).json()
    assert detail["time_column"] == "month"
    kinds = {column["name"]: column["kind"] for column in detail["columns"]}
    assert kinds["revenue"] == kinds["units"] == "numeric"
