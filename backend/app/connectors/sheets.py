from __future__ import annotations

import json
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx
import jwt
import polars as pl

from app.connectors.base import ConnectorAdapter, FormField, TableInfo, TestOutcome
from app.connectors.network import assert_public_url
from app.core.errors import ConnectorError
from app.models.enums import ConnectorStatus, ConnectorType

TOKEN_URL = "https://oauth2.googleapis.com/token"
SHEETS_URL = "https://sheets.googleapis.com/v4/spreadsheets"
SCOPE = "https://www.googleapis.com/auth/spreadsheets.readonly"
GRANT = "urn:ietf:params:oauth:grant-type:jwt-bearer"
ASSERTION_SECONDS = 600
REQUEST_TIMEOUT = httpx.Timeout(15.0, connect=8.0)
SAMPLE_ROWS = 50
MAX_WORKSHEETS = 50
MAX_COLUMNS = 500
METADATA_FIELDS = "properties.title,sheets.properties.title"
VALUE_OPTIONS = (
    ("majorDimension", "ROWS"),
    ("valueRenderOption", "UNFORMATTED_VALUE"),
    ("dateTimeRenderOption", "FORMATTED_STRING"),
)

ID_IN_URL = re.compile(r"/spreadsheets/d/([A-Za-z0-9_-]+)")
SPREADSHEET_ID = re.compile(r"[A-Za-z0-9_-]{20,128}")


@dataclass(slots=True, frozen=True)
class ServiceAccount:
    email: str
    private_key: str
    key_id: str | None

    @classmethod
    def parse(cls, raw: str) -> ServiceAccount:
        try:
            key = json.loads(raw)
        except ValueError as exc:
            raise ConnectorError(
                "The service-account JSON is not valid JSON. Paste the whole key file."
            ) from exc
        if not isinstance(key, dict) or key.get("type") != "service_account":
            raise ConnectorError(
                'This is not a service-account key file: its "type" should be "service_account".'
            )
        email, private_key, key_id = (
            key.get("client_email"),
            key.get("private_key"),
            key.get("private_key_id"),
        )
        if not isinstance(email, str) or not email or not isinstance(private_key, str):
            raise ConnectorError("The service-account key file has no client_email or private_key.")
        return cls(email, private_key, key_id if isinstance(key_id, str) and key_id else None)

    def assertion(self, now: int) -> str:
        try:
            return jwt.encode(
                {
                    "iss": self.email,
                    "scope": SCOPE,
                    "aud": TOKEN_URL,
                    "iat": now,
                    "exp": now + ASSERTION_SECONDS,
                },
                self.private_key,
                algorithm="RS256",
                headers={"kid": self.key_id} if self.key_id else None,
            )
        except (ValueError, TypeError, jwt.PyJWTError) as exc:
            raise ConnectorError(
                "The private key in the service-account JSON could not be read. Paste the key "
                "file exactly as Google issued it."
            ) from exc


@dataclass(slots=True, frozen=True)
class Spreadsheet:
    title: str
    worksheets: list[str]

    def worksheet(self, title: str | None) -> str:
        if not self.worksheets:
            raise ConnectorError("This spreadsheet has no worksheets.")
        if not title:
            return self.worksheets[0]
        if title in self.worksheets:
            return title
        names = ", ".join(f"'{sheet}'" for sheet in self.worksheets[:10])
        raise ConnectorError(f"No worksheet is named '{title}'. This spreadsheet has {names}.")


def _range(title: str, rows: int) -> str:
    return "'" + title.replace("'", "''") + f"'!1:{rows}"


def _listed(body: dict[str, Any], key: str) -> list[Any]:
    found = body.get(key)
    return found if isinstance(found, list) else []


def _body(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


class _Session:
    def __init__(self, client: httpx.Client, account: ServiceAccount, spreadsheet: str) -> None:
        self.client = client
        self.account = account
        self.spreadsheet = spreadsheet
        self._token = self._authorise()

    def _authorise(self) -> str:
        response = self.client.post(
            assert_public_url(TOKEN_URL),
            data={"grant_type": GRANT, "assertion": self.account.assertion(int(time.time()))},
            headers={"Accept": "application/json"},
        )
        body = _body(response)
        token = body.get("access_token")
        if response.status_code >= 400 or not isinstance(token, str) or not token:
            reason = (
                body.get("error_description")
                or body.get("error")
                or (f"HTTP {response.status_code}")
            )
            raise ConnectorError(
                f"Google refused the service-account key ({reason}). Check that the key has not "
                "been deleted or disabled, and that this server's clock is right."
            )
        return token

    def _get(self, path: str, params: tuple[tuple[str, str], ...]) -> dict[str, Any]:
        response = self.client.get(
            assert_public_url(f"{SHEETS_URL}/{self.spreadsheet}{path}"),
            params=params,
            headers={"Authorization": f"Bearer {self._token}", "Accept": "application/json"},
        )
        body = _body(response)
        if response.status_code >= 400 or response.is_redirect:
            raise ConnectorError(self._explain(response.status_code, body))
        return body

    def _explain(self, status: int, body: dict[str, Any]) -> str:
        error = body.get("error")
        message = str(error.get("message") or "") if isinstance(error, dict) else ""
        if status == 403 and (
            "SERVICE_DISABLED" in json.dumps(body) or "has not been used" in message
        ):
            return (
                "The Google Sheets API is not enabled for this service account's project. "
                "Enable it in the Google Cloud console, then test again."
            )
        if status == 403:
            return (
                f"{self.account.email} cannot open this spreadsheet. Share the sheet with that "
                "address; Viewer access is enough."
            )
        if status == 404:
            return "No spreadsheet has that ID, or it has been deleted."
        if status == 429:
            return (
                "Google's Sheets quota for this project is used up for now. Try again in a minute."
            )
        if 300 <= status < 400:
            return "Google redirected the request, so nothing was read."
        return f"Google Sheets returned HTTP {status}" + (f": {message}" if message else ".")

    def spreadsheet_info(self) -> Spreadsheet:
        body = self._get("", (("fields", METADATA_FIELDS), ("includeGridData", "false")))
        worksheets = [
            str(entry["properties"]["title"])
            for entry in _listed(body, "sheets")
            if isinstance(entry, dict)
            and isinstance(entry.get("properties"), dict)
            and entry["properties"].get("title")
        ]
        properties = body.get("properties")
        title = properties.get("title") if isinstance(properties, dict) else None
        return Spreadsheet(title=str(title or self.spreadsheet), worksheets=worksheets)

    def values(self, title: str, rows: int) -> list[list[Any]]:
        body = self._get(f"/values/{quote(_range(title, rows), safe='')}", VALUE_OPTIONS)
        return _listed(body, "values")

    def samples(self, titles: list[str], rows: int) -> list[list[list[Any]]]:
        params = (*VALUE_OPTIONS, *(("ranges", _range(title, rows)) for title in titles))
        body = self._get("/values:batchGet", params)
        return [
            _listed(entry, "values") if isinstance(entry, dict) else []
            for entry in _listed(body, "valueRanges")
        ]


def _present(cell: Any) -> bool:
    return cell is not None and not (isinstance(cell, str) and not cell.strip())


def _names(header: list[Any]) -> list[str]:
    width = max((index + 1 for index, cell in enumerate(header) if _present(cell)), default=0)
    if width > MAX_COLUMNS:
        raise ConnectorError(
            f"The header row has {width} columns; a worksheet import reads at most {MAX_COLUMNS}."
        )
    names: list[str] = []
    for index, cell in enumerate(header[:width]):
        base = str(cell).strip() if _present(cell) else f"column_{index + 1}"
        name, copy = base, 2
        while name in names:
            name, copy = f"{base}_{copy}", copy + 1
        names.append(name)
    return names


def _column(name: str, values: list[Any]) -> pl.Series:
    present = [value for value in values if value is not None]
    if present and all(isinstance(value, bool) for value in present):
        return pl.Series(name, values, dtype=pl.Boolean)
    if present and all(
        isinstance(value, int | float) and not isinstance(value, bool) for value in present
    ):
        whole = all(isinstance(value, int) for value in present)
        return pl.Series(name, values, dtype=pl.Int64 if whole else pl.Float64)
    return pl.Series(
        name, [None if value is None else str(value) for value in values], dtype=pl.Utf8
    )


def frame_of(rows: list[list[Any]]) -> pl.DataFrame:
    if not rows or not any(_present(cell) for cell in rows[0]):
        raise ConnectorError("The worksheet's first row is empty. Put the column names in row 1.")
    names = _names(rows[0])
    body = [row for row in rows[1:] if any(_present(cell) for cell in row)]
    return pl.DataFrame(
        [
            _column(
                name,
                [row[index] if index < len(row) and _present(row[index]) else None for row in body],
            )
            for index, name in enumerate(names)
        ]
    )


class GoogleSheetsAdapter(ConnectorAdapter):
    type = ConnectorType.GOOGLE_SHEETS
    display_name = "Google Sheets"
    supports_import = True
    form_fields = (
        FormField(
            "sheet_id",
            "Spreadsheet ID",
            placeholder="1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms",
            help_text="The long identifier in the sheet's URL, or the whole URL.",
        ),
        FormField("schema_name", "Worksheet name", required=False, placeholder="Sheet1"),
        FormField(
            "service_account_json",
            "Service account JSON",
            secret=True,
            kind="textarea",
            help_text="Share the sheet with this service account's email address.",
        ),
    )

    def _spreadsheet_id(self) -> str:
        raw = self._value("sheet_id").strip()
        found = ID_IN_URL.search(raw)
        candidate = found.group(1) if found else raw
        if not SPREADSHEET_ID.fullmatch(candidate):
            raise ConnectorError(
                "That is not a spreadsheet ID. Copy the long identifier between /d/ and /edit "
                "in the sheet's URL."
            )
        return candidate

    @contextmanager
    def _session(self) -> Iterator[_Session]:
        account = ServiceAccount.parse(self._value("service_account_json"))
        spreadsheet = self._spreadsheet_id()
        try:
            with httpx.Client(timeout=REQUEST_TIMEOUT, follow_redirects=False) as client:
                yield _Session(client, account, spreadsheet)
        except httpx.TimeoutException as exc:
            raise ConnectorError("Google did not answer within 15 seconds.") from exc
        except httpx.HTTPError as exc:
            raise ConnectorError(f"Google could not be reached ({type(exc).__name__}).") from exc

    def test(self) -> TestOutcome:
        if self._missing_required():
            return self._not_configured()

        started = time.perf_counter()
        try:
            with self._session() as session:
                spreadsheet = session.spreadsheet_info()
                spreadsheet.worksheet(self._value("schema_name").strip() or None)
                email = session.account.email
        except ConnectorError as exc:
            return TestOutcome(
                ok=False,
                status=ConnectorStatus.ERROR,
                message=exc.message,
                latency_ms=self._timed(started),
            )

        count = len(spreadsheet.worksheets)
        return TestOutcome(
            ok=True,
            status=ConnectorStatus.CONNECTED,
            message=(
                f"Connected to '{spreadsheet.title}' as {email}: {count} "
                f"worksheet{'s' if count != 1 else ''}."
            ),
            latency_ms=self._timed(started),
        )

    def list_tables(self) -> list[TableInfo]:
        with self._session() as session:
            spreadsheet = session.spreadsheet_info()
            worksheets = spreadsheet.worksheets[:MAX_WORKSHEETS]
            samples = session.samples(worksheets, SAMPLE_ROWS + 1)

        tables = []
        for sheet, rows in zip(worksheets, samples, strict=False):
            if not rows or not any(_present(cell) for cell in rows[0]):
                continue
            frame = frame_of(rows)
            tables.append(
                TableInfo(
                    schema_name=spreadsheet.title,
                    table_name=sheet,
                    columns=[
                        (name, str(dtype), frame[name].null_count() > 0)
                        for name, dtype in zip(frame.columns, frame.dtypes, strict=True)
                    ],
                )
            )
        return tables

    def fetch(
        self, *, schema: str | None, table: str | None, query: str | None, limit: int
    ) -> pl.DataFrame:
        if query and query.strip():
            raise ConnectorError(
                "Google Sheets imports a worksheet; it does not run queries. Pick a worksheet."
            )
        with self._session() as session:
            sheet = session.spreadsheet_info().worksheet(
                table or self._value("schema_name").strip() or None
            )
            rows = session.values(sheet, limit + 1)
        return frame_of(rows).head(limit)
