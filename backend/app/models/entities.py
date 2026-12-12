from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta
from enum import Enum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    event,
    false,
    func,
    insert,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine.interfaces import Dialect
from sqlalchemy.orm import Mapped, declared_attr, mapped_column, relationship
from sqlalchemy.orm.attributes import set_committed_value

from app.core.workspace import DEFAULT_WORKSPACE_ID, DEFAULT_WORKSPACE_NAME
from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, utcnow
from app.models.enums import (
    AccessRole,
    AccessStatus,
    ActualsCheck,
    AlertKind,
    AlertSeverity,
    ArtifactKind,
    ColumnKind,
    ColumnRole,
    ConnectorStatus,
    ConnectorType,
    DatasetStatus,
    DriverKind,
    ExportFormat,
    ExportStatus,
    ForecastFrequency,
    GapFill,
    InsightSeverity,
    InsightType,
    MeasureAggregation,
    ModelKind,
    OutlierTreatment,
    PlanTrigger,
    PointKind,
    RunStatus,
    SeriesStatus,
    SyncMode,
    SyncOutcome,
    SyncState,
)

JSONType = JSON().with_variant(JSONB(), "postgresql")


class RobustEnum(TypeDecorator[Any]):
    impl = String(32)
    cache_ok = True

    def __init__(self, enum_cls: type[Enum], _name: str | None = None) -> None:
        self.enum_cls = enum_cls
        super().__init__()

    def process_bind_param(self, value: Any, _dialect: Dialect) -> str | None:
        if value is None:
            return None
        if isinstance(value, self.enum_cls):
            return str(value.value)
        return str(value)

    def process_result_value(self, value: Any, _dialect: Dialect) -> Any:
        if value is None:
            return None
        if isinstance(value, self.enum_cls):
            return value
        try:
            return self.enum_cls(value)
        except ValueError:
            pass
        try:
            return self.enum_cls[value]
        except KeyError:
            pass
        val_str = str(value).lower()
        for member in self.enum_cls:
            if member.value.lower() == val_str or member.name.lower() == val_str:
                return member
        raise LookupError(
            f"'{value}' is not among defined enum values for {self.enum_cls.__name__}"
        )


class Period(TypeDecorator[date]):
    impl = DateTime(timezone=False)
    cache_ok = True

    def process_bind_param(self, value: date | None, _dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value.replace(tzinfo=None)
        return datetime.combine(value, time())

    def process_result_value(self, value: Any, _dialect: Dialect) -> date | None:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value.date() if value.time() == time() else value
        return value


def period_through(column: Any, end: date) -> Any:
    if isinstance(end, datetime):
        return column <= end
    return column < datetime.combine(end + timedelta(days=1), time())


def with_hours(points: list[ForecastPoint]) -> list[ForecastPoint]:
    if any(isinstance(point.period, datetime) for point in points):
        for point in points:
            if not isinstance(point.period, datetime):
                set_committed_value(point, "period", datetime.combine(point.period, time()))
    return points


def _enum(enum_cls: type, name: str) -> RobustEnum:
    return RobustEnum(enum_cls, name)


class Workspace(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "workspaces"

    name: Mapped[str] = mapped_column(String(120), nullable=False)

    __table_args__ = (UniqueConstraint("name", name="uq_workspaces_name"),)


@event.listens_for(Workspace.__table__, "after_create")
def _open_the_default_workspace(target: Any, connection: Any, **_kw: Any) -> None:
    connection.execute(
        insert(target).values(
            id=DEFAULT_WORKSPACE_ID,
            name=DEFAULT_WORKSPACE_NAME,
            created_at=utcnow(),
            updated_at=utcnow(),
        )
    )


class WorkspaceScoped:
    @declared_attr
    def workspace_id(cls) -> Mapped[uuid.UUID]:
        return mapped_column(ForeignKey("workspaces.id"), nullable=False, index=True)


class WorkspaceMember(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "workspace_members"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("app_users.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[AccessRole] = mapped_column(
        _enum(AccessRole, "workspace_role"), default=AccessRole.MEMBER, nullable=False
    )
    added_by: Mapped[str | None] = mapped_column(String(320))

    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id", name="uq_workspace_members_member"),
        Index("ix_workspace_members_user", "user_id"),
    )


class ServiceAccount(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "service_accounts"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    permissions: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    token_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(320))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("workspace_id", "name", name="uq_service_accounts_workspace_name"),
        UniqueConstraint("token_hash", name="uq_service_accounts_token_hash"),
    )


class Connector(WorkspaceScoped, UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "connectors"

    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("app_users.id", ondelete="SET NULL")
    )

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    type: Mapped[ConnectorType] = mapped_column(_enum(ConnectorType, "connector_type"))
    status: Mapped[ConnectorStatus] = mapped_column(
        _enum(ConnectorStatus, "connector_status"), default=ConnectorStatus.NOT_CONFIGURED
    )

    config: Mapped[dict] = mapped_column(JSONType, default=dict)
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)

    credential: Mapped[ConnectorCredential | None] = relationship(
        back_populates="connector", cascade="all, delete-orphan", uselist=False
    )
    datasets: Mapped[list[Dataset]] = relationship(back_populates="connector")

    __table_args__ = (
        UniqueConstraint("workspace_id", "name", name="uq_connectors_workspace_name"),
        Index("ix_connectors_created_by", "created_by_user_id"),
    )


class ConnectorSync(WorkspaceScoped, UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "connector_syncs"

    connector_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("connectors.id", ondelete="CASCADE"), nullable=False
    )
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("app_users.id", ondelete="SET NULL")
    )
    schema_name: Mapped[str | None] = mapped_column(String(200))
    table_name: Mapped[str | None] = mapped_column(String(200))
    query: Mapped[str | None] = mapped_column(Text)
    row_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    cursor_column: Mapped[str | None] = mapped_column(String(200))
    cursor_value: Mapped[str | None] = mapped_column(String(200))
    interval_minutes: Mapped[int | None] = mapped_column(Integer)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    state: Mapped[SyncState] = mapped_column(
        _enum(SyncState, "sync_state"), nullable=False, default=SyncState.HEALTHY
    )
    running_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    review_reason: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        UniqueConstraint("dataset_id", name="uq_connector_syncs_dataset"),
        Index("ix_connector_syncs_connector", "connector_id"),
        Index("ix_connector_syncs_due", "next_run_at"),
        Index("ix_connector_syncs_created_by", "created_by_user_id"),
    )


class SyncAttempt(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "connector_sync_attempts"

    sync_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("connector_syncs.id", ondelete="CASCADE"), nullable=False
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    mode: Mapped[SyncMode] = mapped_column(_enum(SyncMode, "sync_mode"), nullable=False)
    outcome: Mapped[SyncOutcome] = mapped_column(_enum(SyncOutcome, "sync_outcome"), nullable=False)
    rows_fetched: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_total: Mapped[int | None] = mapped_column(Integer)
    cursor_from: Mapped[str | None] = mapped_column(String(200))
    cursor_to: Mapped[str | None] = mapped_column(String(200))
    version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("dataset_versions.id", ondelete="SET NULL")
    )
    message: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        Index("ix_connector_sync_attempts_sync_started", "sync_id", "started_at"),
        Index("ix_connector_sync_attempts_version", "version_id"),
    )


class ConnectorCredential(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "connector_credentials"

    connector_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("connectors.id", ondelete="CASCADE"), nullable=False, unique=True
    )

    encrypted_payload: Mapped[str] = mapped_column(Text, nullable=False)

    key_names: Mapped[list] = mapped_column(JSONType, default=list)

    connector: Mapped[Connector] = relationship(back_populates="credential")


class Dataset(WorkspaceScoped, UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "datasets"

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    original_filename: Mapped[str | None] = mapped_column(String(400))
    source_kind: Mapped[str] = mapped_column(String(32), default="upload")
    connector_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("connectors.id", ondelete="SET NULL")
    )
    status: Mapped[DatasetStatus] = mapped_column(
        _enum(DatasetStatus, "dataset_status"), default=DatasetStatus.UPLOADED
    )

    file_size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    column_count: Mapped[int] = mapped_column(Integer, default=0)
    missing_value_count: Mapped[int] = mapped_column(Integer, default=0)

    parquet_path: Mapped[str | None] = mapped_column(String(600))
    raw_path: Mapped[str | None] = mapped_column(String(600))
    content_sha256: Mapped[str | None] = mapped_column(String(64))

    date_range_start: Mapped[date | None] = mapped_column(Date)
    date_range_end: Mapped[date | None] = mapped_column(Date)

    time_column: Mapped[str | None] = mapped_column(String(200))
    target_column: Mapped[str | None] = mapped_column(String(200))
    frequency: Mapped[ForecastFrequency | None] = mapped_column(
        _enum(ForecastFrequency, "dataset_frequency")
    )
    horizon: Mapped[int | None] = mapped_column(Integer)

    error_message: Mapped[str | None] = mapped_column(Text)
    intake: Mapped[dict] = mapped_column(JSONType, default=dict)
    run_defaults: Mapped[dict | None] = mapped_column(JSONType)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("app_users.id", ondelete="SET NULL")
    )

    connector: Mapped[Connector | None] = relationship(back_populates="datasets")
    columns: Mapped[list[DatasetColumn]] = relationship(
        back_populates="dataset", cascade="all, delete-orphan", order_by="DatasetColumn.position"
    )
    runs: Mapped[list[ForecastRun]] = relationship(
        back_populates="dataset",
        cascade="all, delete-orphan",
        foreign_keys="ForecastRun.dataset_id",
    )

    __table_args__ = (
        Index("ix_datasets_created", "created_at"),
        Index("ix_datasets_connector", "connector_id"),
        Index("ix_datasets_created_by", "created_by_user_id"),
    )


class DatasetVersion(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "dataset_versions"

    dataset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False
    )
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    config_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    config: Mapped[dict] = mapped_column(JSONType, nullable=False)
    parquet_path: Mapped[str] = mapped_column(String(600), nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    date_range_start: Mapped[date | None] = mapped_column(Date)
    date_range_end: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("dataset_id", "number", name="uq_dataset_versions_number"),
        UniqueConstraint(
            "dataset_id", "content_sha256", "config_sha256", name="uq_dataset_versions_digest"
        ),
    )


class DatasetColumn(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "dataset_columns"

    dataset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    position: Mapped[int] = mapped_column(Integer, default=0)
    kind: Mapped[ColumnKind] = mapped_column(_enum(ColumnKind, "column_kind"))
    role: Mapped[ColumnRole] = mapped_column(
        _enum(ColumnRole, "column_role"), default=ColumnRole.IGNORED
    )
    dtype: Mapped[str] = mapped_column(String(64), default="unknown")

    null_count: Mapped[int] = mapped_column(Integer, default=0)
    distinct_count: Mapped[int] = mapped_column(Integer, default=0)
    min_value: Mapped[str | None] = mapped_column(String(200))
    max_value: Mapped[str | None] = mapped_column(String(200))
    mean_value: Mapped[float | None] = mapped_column(Float)
    sample_values: Mapped[list] = mapped_column(JSONType, default=list)

    parsed_as: Mapped[str | None] = mapped_column(String(40))

    is_date_candidate: Mapped[bool] = mapped_column(Boolean, default=False)
    is_target_candidate: Mapped[bool] = mapped_column(Boolean, default=False)

    dataset: Mapped[Dataset] = relationship(back_populates="columns")

    __table_args__ = (
        UniqueConstraint("dataset_id", "name", name="uq_dataset_columns_dataset_name"),
    )


class ForecastBatch(WorkspaceScoped, UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "forecast_batches"

    dataset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("app_users.id", ondelete="SET NULL")
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    measures: Mapped[list] = mapped_column(JSONType, default=list)

    __table_args__ = (Index("ix_forecast_batches_dataset_created", "dataset_id", "created_at"),)


class ForecastPlan(WorkspaceScoped, UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "forecast_plans"

    dataset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("app_users.id", ondelete="SET NULL")
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    settings: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    interval_minutes: Mapped[int | None] = mapped_column(Integer)
    on_new_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_content_sha256: Mapped[str | None] = mapped_column(String(64))
    last_error: Mapped[str | None] = mapped_column(Text)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_forecast_plans_dataset", "dataset_id"),
        Index("ix_forecast_plans_due", "next_run_at"),
        Index("ix_forecast_plans_created_by", "created_by_user_id"),
    )


class ForecastRun(WorkspaceScoped, UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "forecast_runs"

    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("app_users.id", ondelete="SET NULL")
    )

    dataset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[RunStatus] = mapped_column(
        _enum(RunStatus, "run_status"), default=RunStatus.PENDING
    )
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    stage: Mapped[str] = mapped_column(String(80), default="queued")

    time_column: Mapped[str] = mapped_column(String(200), nullable=False)
    target_column: Mapped[str] = mapped_column(String(200), nullable=False)
    weight_column: Mapped[str | None] = mapped_column(String(200))
    region_column: Mapped[str | None] = mapped_column(String(200))
    category_column: Mapped[str | None] = mapped_column(String(200))

    group_by: Mapped[list] = mapped_column(JSONType, default=list)
    series_count: Mapped[int] = mapped_column(Integer, default=0)

    leading_columns: Mapped[list] = mapped_column(JSONType, default=list)

    frequency: Mapped[ForecastFrequency] = mapped_column(_enum(ForecastFrequency, "run_frequency"))
    horizon: Mapped[int] = mapped_column(Integer, nullable=False)
    confidence_level: Mapped[float] = mapped_column(Float, default=0.8)
    aggregation: Mapped[MeasureAggregation] = mapped_column(
        _enum(MeasureAggregation, "measure_aggregation"), default=MeasureAggregation.SUM
    )
    gap_fill: Mapped[GapFill] = mapped_column(_enum(GapFill, "gap_fill"), default=GapFill.AUTO)
    outlier_treatment: Mapped[OutlierTreatment] = mapped_column(
        _enum(OutlierTreatment, "outlier_treatment"), default=OutlierTreatment.NONE
    )

    options: Mapped[dict] = mapped_column(JSONType, default=dict)
    task_id: Mapped[str | None] = mapped_column(String(64), index=True)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    claim_token: Mapped[str | None] = mapped_column(String(36))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    retry_of_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("forecast_runs.id", ondelete="SET NULL")
    )
    batch_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("forecast_batches.id", ondelete="SET NULL")
    )
    unit: Mapped[str | None] = mapped_column(String(40))
    dataset_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("dataset_versions.id", ondelete="SET NULL")
    )
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("forecast_plans.id", ondelete="SET NULL")
    )
    plan_trigger: Mapped[PlanTrigger | None] = mapped_column(_enum(PlanTrigger, "plan_trigger"))

    selected_model: Mapped[ModelKind | None] = mapped_column(_enum(ModelKind, "selected_model"))
    selection_rationale: Mapped[str | None] = mapped_column(Text)

    used_fallback: Mapped[bool] = mapped_column(Boolean, default=False)
    fallback_reason: Mapped[str | None] = mapped_column(Text)

    history_start: Mapped[date | None] = mapped_column(Period)
    history_end: Mapped[date | None] = mapped_column(Period)
    forecast_start: Mapped[date | None] = mapped_column(Period)
    forecast_end: Mapped[date | None] = mapped_column(Period)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_message: Mapped[str | None] = mapped_column(Text)

    scored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scored_dataset_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("datasets.id", ondelete="SET NULL")
    )
    scored_periods: Mapped[int] = mapped_column(Integer, default=0)
    scored_through: Mapped[date | None] = mapped_column(Date)
    realized_wmape: Mapped[float | None] = mapped_column(Float)
    realized_mae: Mapped[float | None] = mapped_column(Float)
    realized_bias: Mapped[float | None] = mapped_column(Float)
    realized_coverage: Mapped[float | None] = mapped_column(Float)
    actuals_feed_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("actuals_feeds.id", ondelete="SET NULL")
    )
    scored_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("dataset_versions.id", ondelete="SET NULL")
    )
    actuals_check: Mapped[ActualsCheck | None] = mapped_column(_enum(ActualsCheck, "actuals_check"))

    dataset: Mapped[Dataset] = relationship(back_populates="runs", foreign_keys=[dataset_id])
    candidates: Mapped[list[ModelCandidate]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    metrics: Mapped[list[ForecastMetric]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    points: Mapped[list[ForecastPoint]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="ForecastPoint.period"
    )
    series: Mapped[list[ForecastSeries]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="ForecastSeries.level"
    )
    regional: Mapped[list[RegionalForecast]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    categories: Mapped[list[CategoryForecast]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    drivers: Mapped[list[ForecastDriver]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    insights: Mapped[list[Insight]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    llm_usage_events: Mapped[list[LlmUsageEvent]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    exports: Mapped[list[ExportJob]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    scenarios: Mapped[list[ForecastScenario]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="ForecastScenario.created_at"
    )

    __table_args__ = (
        CheckConstraint("horizon > 0", name="ck_forecast_runs_horizon_positive"),
        UniqueConstraint(
            "workspace_id", "idempotency_key", name="uq_forecast_runs_workspace_idempotency_key"
        ),
        Index("ix_forecast_runs_status_created", "status", "created_at"),
        Index("ix_forecast_runs_dataset_created", "dataset_id", "created_at"),
        Index("ix_forecast_runs_created_by", "created_by_user_id"),
        Index(
            "ix_forecast_runs_completed_lookup",
            "status",
            "completed_at",
            "created_at",
        ),
        Index("ix_forecast_runs_scored_dataset", "scored_dataset_id"),
        Index("ix_forecast_runs_retry_of", "retry_of_run_id"),
        Index("ix_forecast_runs_batch", "batch_id"),
        Index("ix_forecast_runs_dataset_version", "dataset_version_id"),
        Index("ix_forecast_runs_scored_version", "scored_version_id"),
        Index("ix_forecast_runs_actuals_feed", "actuals_feed_id"),
        Index("ix_forecast_runs_plan_created", "plan_id", "created_at"),
    )


class ModelCandidate(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "model_candidates"

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("forecast_runs.id", ondelete="CASCADE"), nullable=False
    )
    model: Mapped[ModelKind] = mapped_column(_enum(ModelKind, "candidate_model"))
    rank: Mapped[int] = mapped_column(Integer, default=0)
    selected: Mapped[bool] = mapped_column(Boolean, default=False)

    mae: Mapped[float | None] = mapped_column(Float)
    rmse: Mapped[float | None] = mapped_column(Float)
    smape: Mapped[float | None] = mapped_column(Float)
    wmape: Mapped[float | None] = mapped_column(Float)
    mase: Mapped[float | None] = mapped_column(Float)
    winkler: Mapped[float | None] = mapped_column(Float)
    score: Mapped[float | None] = mapped_column(Float)

    folds: Mapped[int] = mapped_column(Integer, default=0)
    fit_seconds: Mapped[float | None] = mapped_column(Float)
    params: Mapped[dict] = mapped_column(JSONType, default=dict)
    failed: Mapped[bool] = mapped_column(Boolean, default=False)
    failure_reason: Mapped[str | None] = mapped_column(Text)
    folds_planned: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    folds_failed: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    folds_unconverged: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    budget_seconds: Mapped[float | None] = mapped_column(Float)
    stopped_by_budget: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )

    run: Mapped[ForecastRun] = relationship(back_populates="candidates")

    __table_args__ = (UniqueConstraint("run_id", "model", name="uq_model_candidates_run_model"),)


class ForecastMetric(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "forecast_metrics"

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("forecast_runs.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str] = mapped_column(String(24), default="absolute")

    previous_value: Mapped[float | None] = mapped_column(Float)

    run: Mapped[ForecastRun] = relationship(back_populates="metrics")

    __table_args__ = (UniqueConstraint("run_id", "name", name="uq_forecast_metrics_run_name"),)


class ForecastSeries(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "forecast_series"

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("forecast_runs.id", ondelete="CASCADE"), nullable=False
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("forecast_series.id", ondelete="CASCADE")
    )
    level: Mapped[int] = mapped_column(Integer, default=0)

    key: Mapped[dict] = mapped_column(JSONType, default=dict)
    label: Mapped[str] = mapped_column(String(400), nullable=False)

    status: Mapped[SeriesStatus] = mapped_column(
        _enum(SeriesStatus, "series_status"), default=SeriesStatus.FORECAST
    )
    blocked_reason: Mapped[str | None] = mapped_column(Text)

    model: Mapped[ModelKind | None] = mapped_column(_enum(ModelKind, "series_model"))
    wmape: Mapped[float | None] = mapped_column(Float)
    mase: Mapped[float | None] = mapped_column(Float)
    accuracy: Mapped[float | None] = mapped_column(Float)
    accuracy_measured: Mapped[bool] = mapped_column(Boolean, default=False)
    folds: Mapped[int] = mapped_column(Integer, default=0)

    forecast_total: Mapped[float] = mapped_column(Float, default=0.0)
    model_forecast_total: Mapped[float | None] = mapped_column(Float)
    selection: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    current_total: Mapped[float] = mapped_column(Float, default=0.0)
    prior_total: Mapped[float | None] = mapped_column(Float)
    share: Mapped[float | None] = mapped_column(Float)

    scored_periods: Mapped[int] = mapped_column(Integer, default=0)
    realized_wmape: Mapped[float | None] = mapped_column(Float)
    realized_actual_total: Mapped[float | None] = mapped_column(Float)

    run: Mapped[ForecastRun] = relationship(back_populates="series")
    children: Mapped[list[ForecastSeries]] = relationship(
        back_populates="parent", cascade="all, delete-orphan"
    )
    parent: Mapped[ForecastSeries | None] = relationship(
        back_populates="children", remote_side="ForecastSeries.id"
    )

    __table_args__ = (
        Index("ix_forecast_series_run_level", "run_id", "level"),
        Index("ix_forecast_series_parent", "parent_id"),
    )


class ForecastPoint(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "forecast_points"

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("forecast_runs.id", ondelete="CASCADE"), nullable=False
    )
    series_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("forecast_series.id", ondelete="CASCADE")
    )
    period: Mapped[date] = mapped_column(Period, nullable=False)
    kind: Mapped[PointKind] = mapped_column(_enum(PointKind, "point_kind"))

    actual: Mapped[float | None] = mapped_column(Float)
    forecast: Mapped[float | None] = mapped_column(Float)
    lower_bound: Mapped[float | None] = mapped_column(Float)
    upper_bound: Mapped[float | None] = mapped_column(Float)
    best_case: Mapped[float | None] = mapped_column(Float)
    base_case: Mapped[float | None] = mapped_column(Float)
    worst_case: Mapped[float | None] = mapped_column(Float)

    run: Mapped[ForecastRun] = relationship(back_populates="points")

    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "series_id",
            "period",
            "kind",
            name="uq_forecast_points_run_series_period_kind",
        ),
        Index("ix_forecast_points_run_period", "run_id", "period"),
        Index("ix_forecast_points_run_series_period", "run_id", "series_id", "period"),
    )


class ActualsFeed(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "actuals_feeds"

    dataset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    time_column: Mapped[str] = mapped_column(String(200), nullable=False)
    target_column: Mapped[str] = mapped_column(String(200), nullable=False)
    frequency: Mapped[ForecastFrequency] = mapped_column(
        _enum(ForecastFrequency, "feed_frequency"), nullable=False
    )
    aggregation: Mapped[MeasureAggregation] = mapped_column(
        _enum(MeasureAggregation, "feed_aggregation"), nullable=False
    )

    __table_args__ = (
        UniqueConstraint(
            "dataset_id",
            "time_column",
            "target_column",
            "frequency",
            "aggregation",
            name="uq_actuals_feeds_measure",
        ),
    )


class ActualObservation(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "actual_observations"

    dataset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False
    )
    feed_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("actuals_feeds.id", ondelete="CASCADE")
    )
    series_key: Mapped[str] = mapped_column(String(600), nullable=False, default="")
    target_date: Mapped[date] = mapped_column(Date, nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    revised_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source_dataset_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("datasets.id", ondelete="SET NULL")
    )

    dataset: Mapped[Dataset] = relationship(foreign_keys=[dataset_id])

    __table_args__ = (
        UniqueConstraint(
            "feed_id",
            "series_key",
            "target_date",
            "revised_at",
            name="uq_actual_observations_reading",
        ),
        Index("ix_actual_observations_lookup", "feed_id", "series_key", "target_date"),
        Index("ix_actual_observations_revised", "feed_id", "revised_at"),
        Index("ix_actual_observations_dataset", "dataset_id"),
        Index("ix_actual_observations_source_dataset", "source_dataset_id"),
    )


class DriverValue(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "driver_values"

    dataset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    kind: Mapped[DriverKind] = mapped_column(_enum(DriverKind, "driver_kind"), nullable=False)
    series_key: Mapped[str] = mapped_column(String(600), nullable=False, default="")
    target_date: Mapped[date] = mapped_column(Date, nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    source: Mapped[str] = mapped_column(String(300), nullable=False)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "dataset_id",
            "name",
            "series_key",
            "target_date",
            "published_at",
            name="uq_driver_values_version",
        ),
        Index("ix_driver_values_lookup", "dataset_id", "name", "series_key"),
    )


class Artifact(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "artifacts"

    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[ArtifactKind] = mapped_column(_enum(ArtifactKind, "artifact_kind"), nullable=False)
    suffix: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    object_key: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
    stored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (UniqueConstraint("digest", name="uq_artifacts_digest"),)


class RegionalForecast(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "regional_forecasts"

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("forecast_runs.id", ondelete="CASCADE"), nullable=False
    )
    region: Mapped[str] = mapped_column(String(120), nullable=False)
    forecast_value: Mapped[float] = mapped_column(Float, nullable=False)
    prior_year_value: Mapped[float | None] = mapped_column(Float)
    change_vs_last_year: Mapped[float | None] = mapped_column(Float)
    accuracy: Mapped[float | None] = mapped_column(Float)
    model: Mapped[ModelKind | None] = mapped_column(_enum(ModelKind, "segment_model"))
    accuracy_measured: Mapped[bool] = mapped_column(Boolean, default=False)
    share: Mapped[float | None] = mapped_column(Float)

    run: Mapped[ForecastRun] = relationship(back_populates="regional")

    __table_args__ = (
        UniqueConstraint("run_id", "region", name="uq_regional_forecasts_run_region"),
    )


class CategoryForecast(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "category_forecasts"

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("forecast_runs.id", ondelete="CASCADE"), nullable=False
    )
    category: Mapped[str] = mapped_column(String(120), nullable=False)
    forecast_value: Mapped[float] = mapped_column(Float, nullable=False)
    prior_year_value: Mapped[float | None] = mapped_column(Float)
    share: Mapped[float] = mapped_column(Float, default=0.0)
    change_vs_last_year: Mapped[float | None] = mapped_column(Float)
    accuracy: Mapped[float | None] = mapped_column(Float)
    model: Mapped[ModelKind | None] = mapped_column(_enum(ModelKind, "segment_model"))
    accuracy_measured: Mapped[bool] = mapped_column(Boolean, default=False)
    rank: Mapped[int] = mapped_column(Integer, default=0)

    run: Mapped[ForecastRun] = relationship(back_populates="categories")

    __table_args__ = (
        UniqueConstraint("run_id", "category", name="uq_category_forecasts_run_category"),
    )


class ForecastDriver(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "forecast_drivers"

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("forecast_runs.id", ondelete="CASCADE"), nullable=False
    )
    driver: Mapped[str] = mapped_column(String(120), nullable=False)
    impact_value: Mapped[float] = mapped_column(Float, nullable=False)
    impact_pct: Mapped[float] = mapped_column(Float, default=0.0)
    change_vs_last_year: Mapped[float | None] = mapped_column(Float)
    direction: Mapped[str] = mapped_column(String(16), default="flat")

    trend: Mapped[list] = mapped_column(JSONType, default=list)
    rank: Mapped[int] = mapped_column(Integer, default=0)
    method: Mapped[str] = mapped_column(String(64), default="decomposition")

    run: Mapped[ForecastRun] = relationship(back_populates="drivers")

    __table_args__ = (UniqueConstraint("run_id", "driver", name="uq_forecast_drivers_run_driver"),)


class ForecastScenario(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "forecast_scenarios"

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("forecast_runs.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    volume_multiplier: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    target_shift_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    driver_multipliers: Mapped[dict] = mapped_column(JSONType, default=dict)
    result: Mapped[dict] = mapped_column(JSONType, default=dict)

    run: Mapped[ForecastRun] = relationship(back_populates="scenarios")

    __table_args__ = (
        CheckConstraint(
            "volume_multiplier >= 0.1 AND volume_multiplier <= 10",
            name="ck_forecast_scenarios_volume_multiplier",
        ),
        CheckConstraint(
            "target_shift_pct >= -90 AND target_shift_pct <= 1000",
            name="ck_forecast_scenarios_target_shift",
        ),
        Index("ix_forecast_scenarios_run_created", "run_id", "created_at"),
    )


class Insight(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "insights"

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("forecast_runs.id", ondelete="CASCADE"), nullable=False
    )
    type: Mapped[InsightType] = mapped_column(_enum(InsightType, "insight_type"))
    severity: Mapped[InsightSeverity] = mapped_column(_enum(InsightSeverity, "insight_severity"))
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    suggested_action: Mapped[str] = mapped_column(Text, nullable=False)

    source_title: Mapped[str] = mapped_column(Text, nullable=False)
    source_explanation: Mapped[str] = mapped_column(Text, nullable=False)
    source_action: Mapped[str] = mapped_column(Text, nullable=False)

    metric_name: Mapped[str] = mapped_column(String(80), nullable=False)
    metric_value: Mapped[float] = mapped_column(Float, nullable=False)
    metric_unit: Mapped[str] = mapped_column(String(24), default="absolute")
    supporting_data: Mapped[dict] = mapped_column(JSONType, default=dict)

    rank: Mapped[int] = mapped_column(Integer, default=0)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    llm_rewritten: Mapped[bool] = mapped_column(Boolean, default=False)

    run: Mapped[ForecastRun] = relationship(back_populates="insights")

    __table_args__ = (Index("ix_insights_run_rank", "run_id", "rank"),)


class LlmUsageEvent(WorkspaceScoped, UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "llm_usage_events"

    run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("forecast_runs.id", ondelete="CASCADE"), nullable=True
    )
    purpose: Mapped[str] = mapped_column(String(64), default="insight_rewrite")
    insight_type: Mapped[str | None] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    applied: Mapped[bool] = mapped_column(Boolean, default=False)

    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    cached_input_tokens: Mapped[int | None] = mapped_column(Integer)
    reasoning_tokens: Mapped[int | None] = mapped_column(Integer)
    total_tokens: Mapped[int | None] = mapped_column(Integer)

    latency_ms: Mapped[float | None] = mapped_column(Float)
    cost_usd: Mapped[float | None] = mapped_column(Float)
    cost_source: Mapped[str] = mapped_column(String(24), default="unavailable")
    error_code: Mapped[str | None] = mapped_column(String(80))

    run: Mapped[ForecastRun | None] = relationship(back_populates="llm_usage_events")

    __table_args__ = (
        Index("ix_llm_usage_created", "created_at"),
        Index("ix_llm_usage_provider_model", "provider", "model"),
        Index("ix_llm_usage_run", "run_id"),
    )


class ExportJob(WorkspaceScoped, UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "export_jobs"

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("forecast_runs.id", ondelete="CASCADE"), nullable=False
    )
    format: Mapped[ExportFormat] = mapped_column(_enum(ExportFormat, "export_format"))
    status: Mapped[ExportStatus] = mapped_column(
        _enum(ExportStatus, "export_status"), default=ExportStatus.PENDING
    )
    file_path: Mapped[str | None] = mapped_column(String(600))
    file_size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    content_sha256: Mapped[str | None] = mapped_column(String(64))
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    run: Mapped[ForecastRun] = relationship(back_populates="exports")

    __table_args__ = (Index("ix_export_jobs_run", "run_id"),)


class SchemaMapping(WorkspaceScoped, UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "schema_mappings"

    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    date_col: Mapped[str] = mapped_column(String(200), nullable=False)
    target_col: Mapped[str] = mapped_column(String(200), nullable=False)
    series_keys: Mapped[list] = mapped_column(JSONType, default=list)
    covariates: Mapped[list] = mapped_column(JSONType, default=list)
    frequency: Mapped[ForecastFrequency | None] = mapped_column(
        _enum(ForecastFrequency, "mapping_frequency")
    )
    aggregation: Mapped[MeasureAggregation | None] = mapped_column(
        _enum(MeasureAggregation, "mapping_aggregation")
    )
    columns: Mapped[dict] = mapped_column(JSONType, default=dict)
    accepted_from_dataset_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("datasets.id", ondelete="SET NULL")
    )

    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "fingerprint", name="uq_schema_mappings_workspace_fingerprint"
        ),
        Index("ix_schema_mappings_dataset", "accepted_from_dataset_id"),
    )


class AppUser(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "app_users"

    subject: Mapped[str | None] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    name: Mapped[str | None] = mapped_column(String(200))
    picture_url: Mapped[str | None] = mapped_column(String(600))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    status: Mapped[AccessStatus] = mapped_column(
        _enum(AccessStatus, "access_status"), default=AccessStatus.PENDING, nullable=False
    )
    role: Mapped[AccessRole] = mapped_column(
        _enum(AccessRole, "access_role"), default=AccessRole.MEMBER, nullable=False
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[str | None] = mapped_column(String(320))
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    invited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    invited_by: Mapped[str | None] = mapped_column(String(320))
    confined: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )
    __table_args__ = (
        UniqueConstraint("subject", name="uq_app_users_subject"),
        UniqueConstraint("email", name="uq_app_users_email"),
        Index("ix_app_users_email", "email"),
        Index("ix_app_users_status", "status"),
        Index("ix_app_users_role", "role"),
    )


class MailOutbox(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "mail_outbox"

    recipients: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    body_text: Mapped[str] = mapped_column(Text, nullable=False)
    body_html: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index(
            "ix_mail_outbox_due",
            "next_attempt_at",
            postgresql_where=text("status = 'pending'"),
            sqlite_where=text("status = 'pending'"),
        ),
    )


class AccessAudit(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "access_audit"

    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    subject_email: Mapped[str] = mapped_column(Text, nullable=False)
    subject_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    actor_email: Mapped[str | None] = mapped_column(Text, nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("ix_access_audit_at", "at"),
        Index("ix_access_audit_subject", "subject_email"),
    )


class Alert(WorkspaceScoped, UUIDPrimaryKeyMixin, Base):
    __tablename__ = "alerts"

    kind: Mapped[AlertKind] = mapped_column(_enum(AlertKind, "alert_kind"), nullable=False)
    severity: Mapped[AlertSeverity] = mapped_column(
        _enum(AlertSeverity, "alert_severity"), nullable=False
    )
    subject_type: Mapped[str] = mapped_column(String(32), nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(120), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("forecast_runs.id", ondelete="SET NULL")
    )
    last_event: Mapped[str | None] = mapped_column(String(120))
    occurrences: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index(
            "uq_alerts_open_fingerprint",
            "fingerprint",
            unique=True,
            postgresql_where=text("resolved_at IS NULL"),
            sqlite_where=text("resolved_at IS NULL"),
        ),
        Index("ix_alerts_resolved_seen", "resolved_at", "last_seen_at"),
        Index("ix_alerts_run", "run_id"),
    )


class DataAudit(WorkspaceScoped, UUIDPrimaryKeyMixin, Base):
    __tablename__ = "data_audit"

    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
    workspace: Mapped[str] = mapped_column(String(80), nullable=False)
    actor_email: Mapped[str | None] = mapped_column(Text)
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(64))
    resource_name: Mapped[str | None] = mapped_column(Text)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    status_code: Mapped[int | None] = mapped_column(Integer)
    request_id: Mapped[str | None] = mapped_column(String(64))
    detail: Mapped[dict | None] = mapped_column(JSONType)

    __table_args__ = (
        Index("ix_data_audit_at", "at"),
        Index("ix_data_audit_resource", "resource_type", "resource_id"),
    )
