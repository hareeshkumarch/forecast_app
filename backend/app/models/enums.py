from enum import StrEnum


class ConnectorType(StrEnum):
    POSTGRESQL = "postgresql"
    MYSQL = "mysql"
    SQLSERVER = "sqlserver"
    CSV = "csv"
    EXCEL = "excel"
    REST_API = "rest_api"
    BIGQUERY = "bigquery"
    SNOWFLAKE = "snowflake"
    REDSHIFT = "redshift"
    GOOGLE_SHEETS = "google_sheets"
    SUPABASE = "supabase"
    SALESFORCE = "salesforce"


class ConnectorStatus(StrEnum):
    NOT_CONFIGURED = "not_configured"
    CONFIGURED = "configured"
    CONNECTED = "connected"
    ERROR = "error"


class SyncState(StrEnum):
    HEALTHY = "healthy"
    FAILING = "failing"
    NEEDS_REVIEW = "needs_review"


class SyncMode(StrEnum):
    INITIAL = "initial"
    SCHEDULED = "scheduled"
    MANUAL = "manual"
    BACKFILL = "backfill"


class SyncOutcome(StrEnum):
    PUBLISHED = "published"
    UNCHANGED = "unchanged"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"


class PlanTrigger(StrEnum):
    MANUAL = "manual"
    SCHEDULE = "schedule"
    NEW_DATA = "new_data"


class DriverKind(StrEnum):
    KNOWN_FUTURE = "known_future"
    AVAILABILITY = "availability"


class ArtifactKind(StrEnum):
    DATASET_VERSION = "dataset_version"
    EXPORT = "export"


class AlertKind(StrEnum):
    RUN_FAILED = "run_failed"
    STALE_INPUT = "stale_input"
    DRIFT = "drift"


class AlertSeverity(StrEnum):
    CRITICAL = "critical"
    WARNING = "warning"


class DatasetStatus(StrEnum):
    UPLOADED = "uploaded"
    PROFILING = "profiling"
    READY = "ready"
    FAILED = "failed"


class SeriesStatus(StrEnum):
    FORECAST = "forecast"
    ESTIMATED = "estimated"
    POOLED = "pooled"
    BLOCKED = "blocked"


class AccessStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class AccessRole(StrEnum):
    ADMIN = "admin"
    MEMBER = "member"
    VIEWER = "viewer"


class ColumnRole(StrEnum):
    TIME = "time"
    TARGET = "target"
    DIMENSION = "dimension"
    MEASURE = "measure"
    WEIGHT = "weight"
    IGNORED = "ignored"


class ColumnKind(StrEnum):
    DATE = "date"
    NUMERIC = "numeric"
    CATEGORICAL = "categorical"
    BOOLEAN = "boolean"
    TEXT = "text"


class ForecastFrequency(StrEnum):
    HOURLY = "hourly"
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    YEARLY = "yearly"


class RunStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class ModelKind(StrEnum):
    NAIVE = "naive"
    SEASONAL_NAIVE = "seasonal_naive"
    HOLT_WINTERS = "holt_winters"
    ETS = "ets"
    THETA = "theta"
    CROSTON = "croston"
    SARIMAX = "sarimax"
    PROPHET = "prophet"
    GRADIENT_BOOSTING = "gradient_boosting"
    ENSEMBLE = "ensemble"


class ActualsCheck(StrEnum):
    AGREES = "agrees"
    DIFFERS = "differs"
    NO_OVERLAP = "no_overlap"


class MeasureAggregation(StrEnum):
    SUM = "sum"
    MEAN = "mean"
    MEDIAN = "median"
    LAST = "last"
    MIN = "min"
    MAX = "max"


class GapFill(StrEnum):
    AUTO = "auto"
    INTERPOLATE = "interpolate"
    ZERO = "zero"
    NONE = "none"


class OutlierTreatment(StrEnum):
    NONE = "none"
    WINSORISE = "winsorise"


class IssueSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    SEVERE = "severe"


class PointKind(StrEnum):
    ACTUAL = "actual"
    FITTED = "fitted"
    FORECAST = "forecast"


class InsightType(StrEnum):
    ACCURACY_CHANGE = "accuracy_change"
    FORECAST_GAP = "forecast_gap"
    REGIONAL_GROWTH = "regional_growth"
    CATEGORY_DECLINE = "category_decline"
    ANOMALY = "anomaly"
    CONFIDENCE_WIDENING = "confidence_widening"
    WORST_CASE_RISK = "worst_case_risk"
    DRIVER_POSITIVE = "driver_positive"
    DRIVER_NEGATIVE = "driver_negative"
    RECOMMENDATION = "recommendation"


class InsightSeverity(StrEnum):
    POSITIVE = "positive"
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class ExportFormat(StrEnum):
    CSV = "csv"
    PDF = "pdf"


class ExportStatus(StrEnum):
    PENDING = "pending"
    READY = "ready"
    FAILED = "failed"
