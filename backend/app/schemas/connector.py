from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Annotated

from pydantic import BaseModel, Field, field_validator

from app.models.enums import ConnectorStatus, ConnectorType, SyncMode, SyncOutcome, SyncState
from app.schemas.common import ORMModel, StrictModel

if TYPE_CHECKING:
    from app.services.sync_service import SyncRow


class ConnectorConfig(StrictModel):
    host: str | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    database: str | None = None
    schema_name: str | None = None
    warehouse: str | None = None
    project_id: str | None = None
    account: str | None = None
    endpoint: str | None = None
    sheet_id: str | None = None
    file_path: str | None = None
    ssl: bool = False
    options: dict[str, str] = Field(default_factory=dict)


class ConnectorCreate(StrictModel):
    name: Annotated[str, Field(min_length=1, max_length=120)]
    type: ConnectorType
    config: ConnectorConfig = Field(default_factory=ConnectorConfig)

    credentials: dict[str, str] = Field(default_factory=dict, repr=False)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Connector name cannot be blank.")
        return cleaned


class ConnectorUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    config: ConnectorConfig | None = None
    credentials: dict[str, str] | None = None


class ConnectorTestRequest(BaseModel):
    connector_id: uuid.UUID | None = None
    type: ConnectorType | None = None
    config: ConnectorConfig = Field(default_factory=ConnectorConfig)
    credentials: dict[str, str] = Field(default_factory=dict, repr=False)


class ConnectorTestResult(BaseModel):
    ok: bool
    status: ConnectorStatus
    message: str
    latency_ms: float | None = None
    server_version: str | None = None


class ConnectorRead(ORMModel):
    id: uuid.UUID
    name: str
    type: ConnectorType
    status: ConnectorStatus
    config: dict
    last_tested_at: datetime | None
    last_error: str | None
    created_at: datetime
    updated_at: datetime

    credential_keys: list[str] = Field(default_factory=list)
    supports_import: bool = False


class SchemaColumn(BaseModel):
    name: str
    data_type: str
    nullable: bool = True


class SchemaTable(BaseModel):
    schema_name: str
    table_name: str
    row_estimate: int | None = None
    columns: list[SchemaColumn] = Field(default_factory=list)


class ConnectorSchemaList(BaseModel):
    connector_id: uuid.UUID
    tables: list[SchemaTable]


SyncInterval = Annotated[int, Field(ge=5, le=43_200)]
CursorColumn = Annotated[str, Field(min_length=1, max_length=200)]


class SyncSettings(StrictModel):
    interval_minutes: SyncInterval | None = None
    cursor_column: CursorColumn | None = None


class ConnectorImportRequest(BaseModel):
    schema_name: str | None = None
    table_name: str | None = None

    query: str | None = None
    dataset_name: str | None = None
    row_limit: int = Field(default=500_000, ge=1, le=5_000_000)
    sync: SyncSettings | None = None


class ConnectorSyncUpdate(StrictModel):
    interval_minutes: SyncInterval | None = None
    cursor_column: CursorColumn | None = None
    row_limit: int | None = Field(default=None, ge=1, le=5_000_000)


class ConnectorSyncRun(StrictModel):
    since: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    full: bool = False
    accept_schema: bool = False


class ConnectorSyncRead(BaseModel):
    id: uuid.UUID
    connector_id: uuid.UUID
    connector_name: str
    dataset_id: uuid.UUID
    dataset_name: str
    schema_name: str | None
    table_name: str | None
    query: str | None
    row_limit: int
    cursor_column: str | None
    cursor_value: str | None
    interval_minutes: int | None
    next_run_at: datetime | None
    state: SyncState
    running: bool
    consecutive_failures: int
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    last_error: str | None
    review_reason: str | None
    created_at: datetime

    @classmethod
    def of(cls, row: SyncRow) -> ConnectorSyncRead:
        sync = row.sync
        return cls(
            id=sync.id,
            connector_id=sync.connector_id,
            connector_name=row.connector_name,
            dataset_id=sync.dataset_id,
            dataset_name=row.dataset_name,
            schema_name=sync.schema_name,
            table_name=sync.table_name,
            query=sync.query,
            row_limit=sync.row_limit,
            cursor_column=sync.cursor_column,
            cursor_value=sync.cursor_value,
            interval_minutes=sync.interval_minutes,
            next_run_at=sync.next_run_at,
            state=sync.state,
            running=row.running,
            consecutive_failures=sync.consecutive_failures,
            last_attempt_at=sync.last_attempt_at,
            last_success_at=sync.last_success_at,
            last_error=sync.last_error,
            review_reason=sync.review_reason,
            created_at=sync.created_at,
        )


class SyncAttemptRead(ORMModel):
    id: uuid.UUID
    sync_id: uuid.UUID
    started_at: datetime
    finished_at: datetime
    mode: SyncMode
    outcome: SyncOutcome
    rows_fetched: int
    rows_total: int | None
    cursor_from: str | None
    cursor_to: str | None
    version_id: uuid.UUID | None
    message: str | None
