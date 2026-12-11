import type {
  DiagnosticReport,
  AccuracyReport,
  ActivityRead,
  Alert,
  ApiErrorBody,
  AuditOutcome,
  BatchMeasure,
  BreakdownResponse,
  CapabilitiesResponse,
  CombinedReport,
  DataAuditPage,
  Connector,
  ConnectorSchemaList,
  ConnectorSync,
  ConnectorTestResult,
  ConnectorType,
  ConnectorTypeInfo,
  DashboardFilters,
  DashboardSummary,
  DataQualityResponse,
  Dataset,
  DatasetDetail,
  DatasetPage,
  ApiFeatures,
  CoverageResponse,
  ActualsFeed,
  DatasetDriver,
  DatasetVersion,
  AccessRole,
  AccessStatus,
  CurrentUserRead,
  DatasetProfile,
  ManagedUser,
  OpenApiDocument,
  DatasetSort,
  DatasetUploadResponse,
  DecisionResponse,
  DriverResponse,
  ExportFormat,
  ForecastBatch,
  ForecastFrequency,
  ForecastMetricsResponse,
  ForecastMonitoring,
  ForecastPlan,
  ForecastPointsResponse,
  ForecastProgressEvent,
  ForecastRun,
  ForecastRunPage,
  GapFill,
  HealthResponse,
  InsightResponse,
  InsightRewriteResponse,
  LlmCheckResponse,
  LlmRunFields,
  LlmUsageResponse,
  LogLevel,
  MappingAccept,
  MappingProposal,
  MeasureAggregation,
  ModelKind,
  OutlierTreatment,
  RunSort,
  RunState,
  RunComparison,
  SavedScenario,
  ScenarioSimulation,
  Scorecard,
  SeriesResponse,
  SeriesSort,
  SeriesStatus,
  ServerLogPage,
  SyncAttempt,
  SyncSettings,
  Workspace,
} from "@/types/api";

import { accessToken, refreshedAccessToken } from "@/lib/supabase";
import { chosenWorkspace, WORKSPACE_HEADER } from "@/lib/workspace";

export const API_BASE_URL =
  typeof window === "undefined"
    ? process.env.API_BASE_URL ?? process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000"
    : process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly detail: Record<string, unknown>;
  readonly requestId: string | null;
  readonly retryAfterMs: number | null;

  constructor(
    status: number,
    code: string,
    message: string,
    detail: Record<string, unknown>,
    requestId: string | null = null,
    retryAfterMs: number | null = null,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.detail = detail;
    this.requestId = requestId;
    this.retryAfterMs = retryAfterMs;
  }

  get isRetryable(): boolean {
    return this.status === 0 || this.status === 408 || this.status === 429 || this.status >= 500;
  }

  get isOffline(): boolean {
    return this.code === "offline";
  }
}

const RETRY_AFTER_CEILING_MS = 120_000;

function retryAfterFrom(response: Response, body: ApiErrorBody | null): number | null {
  const header = response.headers.get("Retry-After");
  if (header) {
    const seconds = Number(header);
    if (Number.isFinite(seconds) && seconds >= 0) {
      return Math.min(seconds * 1_000, RETRY_AFTER_CEILING_MS);
    }
    const at = Date.parse(header);
    if (!Number.isNaN(at)) {
      return Math.min(Math.max(0, at - Date.now()), RETRY_AFTER_CEILING_MS);
    }
  }

  const named = body?.error.detail?.retry_after_seconds;
  if (typeof named === "number" && Number.isFinite(named) && named >= 0) {
    return Math.min(named * 1_000, RETRY_AFTER_CEILING_MS);
  }
  return null;
}

function isOffline(): boolean {
  return typeof navigator !== "undefined" && navigator.onLine === false;
}

const DEFAULT_TIMEOUT_MS = 30_000;
const LONG_REQUEST_TIMEOUT_MS = 120_000;

function mutationKey(scope: string): string {
  const suffix = typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  return `${scope}:${suffix}`;
}

function buildQuery(
  params: Record<string, string | number | boolean | string[] | null | undefined>,
): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (Array.isArray(value)) {
      value.forEach((item) => search.append(key, item));
    } else if (value !== null && value !== undefined && value !== "") {
      search.set(key, String(value));
    }
  }
  const query = search.toString();
  return query ? `?${query}` : "";
}

export function filterParams(filters: DashboardFilters): Record<string, string | undefined> {
  return {
    run_id: filters.runId ?? undefined,
    start: filters.start ?? undefined,
    end: filters.end ?? undefined,
    view: filters.view,
  };
}

async function request<T>(
  path: string,
  init?: RequestInit,
  timeoutMs = DEFAULT_TIMEOUT_MS,
): Promise<T> {
  const response = await requestResponse(path, init, timeoutMs);
  return response.status === 204 ? undefined as T : (await response.json()) as T;
}

async function requestResponse(
  path: string,
  init?: RequestInit,
  timeoutMs = DEFAULT_TIMEOUT_MS,
): Promise<Response> {
  const answer = await send(path, init, timeoutMs, false);
  if (!(answer instanceof Unauthorised)) return answer;

  const refreshed = await refreshedAccessToken().catch(() => null);
  if (!refreshed) throw answer.error;

  const retried = await send(path, init, timeoutMs, true);
  if (retried instanceof Unauthorised) throw retried.error;
  return retried;
}

class Unauthorised {
  constructor(readonly error: ApiError) {}
}

async function send(
  path: string,
  init: RequestInit | undefined,
  timeoutMs: number,
  refreshed: boolean,
): Promise<Response | Unauthorised> {
  let response: Response;
  const parentSignal = init?.signal;
  const controller = new AbortController();
  let timedOut = false;

  const abortFromParent = () => controller.abort(parentSignal?.reason);
  if (parentSignal?.aborted) abortFromParent();
  else parentSignal?.addEventListener("abort", abortFromParent, { once: true });

  const timeout = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);

  const headers = new Headers(init?.headers);
  if (!headers.has("Accept")) headers.set("Accept", "application/json");

  const token = refreshed ? await refreshedAccessToken() : await accessToken();
  if (token && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const workspace = chosenWorkspace();
  if (workspace && !headers.has(WORKSPACE_HEADER)) headers.set(WORKSPACE_HEADER, workspace);
  const hasBody = init?.body !== undefined && init.body !== null;
  if (hasBody && !(init?.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const method = (init?.method ?? "GET").toUpperCase();
  const reading = method === "GET" || method === "HEAD";

  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      headers,
      signal: controller.signal,
      cache: reading ? "no-cache" : "no-store",
    });
  } catch (cause) {
    if (parentSignal?.aborted) throw cause;
    if (timedOut) {
      throw new ApiError(
        408,
        "request_timeout",
        "The API took too long to respond. Please try again.",
        { timeout_ms: timeoutMs },
      );
    }
    if (isOffline()) {
      throw new ApiError(
        0,
        "offline",
        "You are offline. This will pick up again as soon as the connection is back.",
        {},
      );
    }
    throw new ApiError(
      0,
      "network_error",
      "Could not reach the API. Check that the backend is running.",
      { cause: String(cause) },
    );
  } finally {
    clearTimeout(timeout);
    parentSignal?.removeEventListener("abort", abortFromParent);
  }

  if (!response.ok) {
    let body: ApiErrorBody | null = null;
    try {
      body = (await response.json()) as ApiErrorBody;
    } catch {
      body = null;
    }
    const failure = new ApiError(
      response.status,
      body?.error.code ?? "http_error",
      body?.error.message ?? `The request failed with status ${response.status}.`,
      body?.error.detail ?? {},
      body?.error.request_id ?? response.headers.get("X-Request-ID"),
      retryAfterFrom(response, body),
    );
    if (response.status === 401 && !refreshed) return new Unauthorised(failure);
    throw failure;
  }

  return response;
}

export const getHealth = (signal?: AbortSignal) =>
  request<HealthResponse>("/api/health", { signal });

export const getCapabilities = (signal?: AbortSignal) =>
  request<CapabilitiesResponse>("/api/health/capabilities", { signal });

export const listConnectors = (signal?: AbortSignal) =>
  request<Connector[]>("/api/connectors", { signal });

export const listConnectorTypes = (signal?: AbortSignal) =>
  request<ConnectorTypeInfo[]>("/api/connectors/types", { signal });

export const createConnector = (payload: {
  name: string;
  type: ConnectorType;
  config: Record<string, unknown>;
  credentials: Record<string, string>;
}) =>
  request<Connector>("/api/connectors", {
    method: "POST",
    body: JSON.stringify(payload),
  });

export const updateConnector = (
  id: string,
  payload: {
    name?: string;
    config?: Record<string, unknown>;
    credentials?: Record<string, string>;
  },
) =>
  request<Connector>(`/api/connectors/${id}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });

export const deleteConnector = (id: string) =>
  request<void>(`/api/connectors/${id}`, { method: "DELETE" });

export const testConnector = (payload: {
  connector_id?: string;
  type?: ConnectorType;
  config?: Record<string, unknown>;
  credentials?: Record<string, string>;
}) =>
  request<ConnectorTestResult>("/api/connectors/test", {
    method: "POST",
    body: JSON.stringify(payload),
  });

export const listConnectorSchemas = (id: string, signal?: AbortSignal) =>
  request<ConnectorSchemaList>(`/api/connectors/${id}/schemas`, { signal });

export const importFromConnector = (
  id: string,
  payload: {
    schema_name?: string | null;
    table_name?: string | null;
    query?: string | null;
    dataset_name?: string | null;
    row_limit?: number;
    sync?: SyncSettings | null;
  },
) =>
  request<Dataset>(`/api/connectors/${id}/import`, {
    method: "POST",
    body: JSON.stringify(payload),
  }, LONG_REQUEST_TIMEOUT_MS);

export const listConnectorSyncs = (signal?: AbortSignal) =>
  request<ConnectorSync[]>("/api/connector-syncs", { signal });

export const listSyncAttempts = (id: string, signal?: AbortSignal) =>
  request<SyncAttempt[]>(`/api/connector-syncs/${id}/attempts`, { signal });

export const updateConnectorSync = (
  id: string,
  payload: { interval_minutes?: number | null; cursor_column?: string | null; row_limit?: number },
) =>
  request<ConnectorSync>(`/api/connector-syncs/${id}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });

export const runConnectorSync = (
  id: string,
  payload: { since?: string | null; full?: boolean; accept_schema?: boolean } = {},
) =>
  request<SyncAttempt>(`/api/connector-syncs/${id}/run`, {
    method: "POST",
    body: JSON.stringify(payload),
  }, LONG_REQUEST_TIMEOUT_MS);

export const stopConnectorSync = (id: string) =>
  request<void>(`/api/connector-syncs/${id}`, { method: "DELETE" });

export interface DatasetQuery {
  search?: string;
  sort?: DatasetSort;
  limit?: number;
  offset?: number;
}

export const listDatasets = (query: DatasetQuery = {}, signal?: AbortSignal) =>
  request<DatasetPage>(`/api/datasets${buildQuery({ ...query })}`, { signal });

export const getDataset = (id: string, signal?: AbortSignal) =>
  request<DatasetDetail>(`/api/datasets/${id}`, { signal });

export const getDatasetQuality = (
  id: string,
  params: {
    time_column: string;
    target_column: string;
    frequency: ForecastFrequency;
    aggregation?: MeasureAggregation;
    gap_fill?: GapFill;
    group_by?: string[];
    max_series?: number;
  },
  signal?: AbortSignal,
) => request<DataQualityResponse>(`/api/datasets/${id}/quality${buildQuery(params)}`, { signal });

export const getCurrentUser = (signal?: AbortSignal) =>
  request<CurrentUserRead>("/api/auth/me", { signal });

export const getManagedUsers = (signal?: AbortSignal) =>
  request<ManagedUser[]>("/api/auth/users", { signal });

export const decideOnUser = (id: string, status: AccessStatus) =>
  request<ManagedUser>(`/api/auth/users/${id}/decision`, {
    method: "POST",
    body: JSON.stringify({ status }),
  });

export const setUserRole = (id: string, role: AccessRole) =>
  request<ManagedUser>(`/api/auth/users/${id}/role`, {
    method: "POST",
    body: JSON.stringify({ role }),
  });

export interface BulkResult {
  changed: number;
  skipped: Record<string, string>;
}

export const decideOnMany = (userIds: string[], status: AccessStatus) =>
  request<BulkResult>("/api/auth/users/decisions", {
    method: "POST",
    body: JSON.stringify({ user_ids: userIds, status }),
  });

export const removeMany = (userIds: string[]) =>
  request<BulkResult>("/api/auth/users/removals", {
    method: "POST",
    body: JSON.stringify({ user_ids: userIds }),
  });

export const removePerson = (id: string) =>
  request<void>(`/api/auth/users/${id}`, { method: "DELETE" });

export const invitePerson = (email: string) =>
  request<ManagedUser>("/api/auth/invite", {
    method: "POST",
    body: JSON.stringify({ email }),
  });

export const getDatasetProfile = (id: string, signal?: AbortSignal) =>
  request<DatasetProfile>(`/api/datasets/${id}/profile`, { signal });

export const getApiFeatures = async (signal?: AbortSignal): Promise<ApiFeatures> => {
  try {
    const features = await request<{
      series_status_filter: boolean;
      dataset_coverage: boolean;
    }>("/api/health/features", { signal });

    return {
      seriesStatusFilter: features.series_status_filter,
      datasetCoverage: features.dataset_coverage,
    };
  } catch {
    const spec = await request<OpenApiDocument>("/openapi.json", { signal });
    const paths = spec.paths ?? {};
    const seriesParams = paths["/api/forecasts/{run_id}/series"]?.get?.parameters ?? [];

    return {
      seriesStatusFilter: seriesParams.some((parameter) => parameter.name === "status"),
      datasetCoverage: "/api/datasets/{dataset_id}/coverage" in paths,
    };
  }
};

export const getDatasetVersions = (id: string, signal?: AbortSignal) =>
  request<DatasetVersion[]>(`/api/datasets/${id}/versions`, { signal });

export const getActualsFeeds = (id: string, signal?: AbortSignal) =>
  request<ActualsFeed[]>(`/api/datasets/${id}/actuals-feeds`, { signal });

export const getDatasetDrivers = (id: string, signal?: AbortSignal) =>
  request<DatasetDriver[]>(`/api/datasets/${id}/drivers`, { signal });

export const getDatasetCoverage = (
  id: string,
  params: { max_series?: number; max_periods?: number } = {},
  signal?: AbortSignal,
) => request<CoverageResponse>(`/api/datasets/${id}/coverage${buildQuery(params)}`, { signal });

export type DateOrder = "auto" | "day_first" | "month_first";

export async function uploadDataset(
  file: File,
  name?: string,
  dateOrder: DateOrder = "auto",
): Promise<DatasetUploadResponse> {
  const form = new FormData();
  form.append("file", file);
  if (name) form.append("name", name);
  form.append("date_order", dateOrder);

  return request<DatasetUploadResponse>("/api/datasets/upload", {
    method: "POST",
    body: form,
  }, LONG_REQUEST_TIMEOUT_MS);
}

export const deleteDataset = ({ id, confirm = false }: { id: string; confirm?: boolean }) =>
  request<void>(`/api/datasets/${id}${buildQuery({ confirm: confirm || null })}`, {
    method: "DELETE",
  });

export interface DatasetDependents {
  forecastRuns: number;
  scoredRuns: number;
}

export function datasetDependents(error: unknown): DatasetDependents | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  const { forecast_runs: forecastRuns, scored_runs: scoredRuns } = error.detail;
  if (typeof forecastRuns !== "number" || typeof scoredRuns !== "number") return null;
  return { forecastRuns, scoredRuns };
}

export const configureDataset = (
  id: string,
  payload: {
    time_column: string;
    target_column: string;
    frequency: ForecastFrequency;
    horizon: number;
    name?: string;
  },
) =>
  request<DatasetDetail>(`/api/datasets/${id}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });

export const getDatasetMapping = (id: string, signal?: AbortSignal) =>
  request<MappingProposal>(`/api/datasets/${id}/mapping`, { signal });

export const acceptDatasetMapping = (id: string, payload: MappingAccept) =>
  request<MappingProposal>(`/api/datasets/${id}/mapping`, {
    method: "POST",
    body: JSON.stringify(payload),
  });

export interface RunQuery {
  search?: string;
  state?: RunState;
  sort?: RunSort;
  limit?: number;
  offset?: number;
}

export const listForecastRuns = (query: RunQuery = {}, signal?: AbortSignal) =>
  request<ForecastRunPage>(`/api/forecasts${buildQuery({ ...query })}`, { signal });

export const getForecastRun = (id: string, signal?: AbortSignal) =>
  request<ForecastRun>(`/api/forecasts/${id}`, { signal });

export const getForecastProgress = (id: string, signal?: AbortSignal) =>
  request<ForecastProgressEvent>(`/api/forecasts/${id}/progress`, { signal });

export const cancelForecastRun = (id: string) =>
  request<ForecastRun>(`/api/forecasts/${id}/cancel`, { method: "POST" });

export const deleteForecastRun = (id: string) =>
  request<void>(`/api/forecasts/${id}`, { method: "DELETE" });

export const retryForecastRun = (id: string) =>
  request<ForecastRun>(`/api/forecasts/${id}/retry`, {
    method: "POST",
    headers: { "Idempotency-Key": mutationKey(`retry:${id}`) },
  });

export const MAX_GROUPING_DEPTH = 4;

export type ForecastRunPayload = {
  dataset_id: string;
  name?: string;
  time_column?: string | null;
  target_column?: string | null;
  weight_column?: string | null;
  region_column?: string | null;
  category_column?: string | null;
  group_by?: string[];
  frequency?: ForecastFrequency | null;
  horizon?: number | null;
  confidence_level?: number;
  aggregation?: MeasureAggregation;
  unit?: string | null;
  gap_fill?: GapFill;
  outlier_treatment?: OutlierTreatment;
  max_folds?: number | null;
  max_series?: number | null;
  metric_weights?: Record<string, number> | null;
  sarimax_order?: number[] | null;
  gbm_max_depth?: number | null;
  gbm_learning_rate?: number | null;
  candidate_models?: ModelKind[] | null;
  prophet_changepoint_prior_scale?: number | null;
  outlier_mad_threshold?: number | null;
  complexity_penalty_scale?: number | null;
  driver_columns?: string[] | null;
  known_future_drivers?: string[] | null;
  availability_driver?: string | null;
} & Partial<LlmRunFields>;

export const startForecast = (payload: ForecastRunPayload) =>
  request<ForecastRun>("/api/forecasts/run", {
    method: "POST",
    headers: { "Idempotency-Key": mutationKey("forecast") },
    body: JSON.stringify(payload),
  });

export type ForecastBatchPayload = Omit<
  ForecastRunPayload,
  "target_column" | "aggregation" | "unit"
> & { measures: BatchMeasure[] };

export const startForecastBatch = (payload: ForecastBatchPayload) =>
  request<ForecastBatch>("/api/forecast-batches", {
    method: "POST",
    body: JSON.stringify(payload),
  });

export const getForecastBatch = (id: string, signal?: AbortSignal) =>
  request<ForecastBatch>(`/api/forecast-batches/${id}`, { signal });

export const retryForecastBatch = (id: string) =>
  request<ForecastBatch>(`/api/forecast-batches/${id}/retry`, { method: "POST" });

export type ForecastPlanPayload = {
  name: string;
  run: ForecastRunPayload;
  interval_minutes: number | null;
  on_new_data: boolean;
};

export type ForecastPlanChange = Partial<
  Pick<ForecastPlan, "name" | "interval_minutes" | "on_new_data" | "enabled">
>;

export const listForecastPlans = (signal?: AbortSignal) =>
  request<ForecastPlan[]>("/api/forecast-plans", { signal });

export const createForecastPlan = (payload: ForecastPlanPayload) =>
  request<ForecastPlan>("/api/forecast-plans", {
    method: "POST",
    body: JSON.stringify(payload),
  });

export const updateForecastPlan = (id: string, payload: ForecastPlanChange) =>
  request<ForecastPlan>(`/api/forecast-plans/${id}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });

export const runForecastPlan = (id: string) =>
  request<ForecastRun>(`/api/forecast-plans/${id}/run`, { method: "POST" });

export const deleteForecastPlan = (id: string) =>
  request<void>(`/api/forecast-plans/${id}`, { method: "DELETE" });

export const listAlerts = (signal?: AbortSignal) =>
  request<Alert[]>("/api/alerts", { signal });

export const acknowledgeAlert = (id: string) =>
  request<Alert>(`/api/alerts/${id}/acknowledge`, { method: "POST" });

export type AuditQuery = {
  resource_type?: string;
  outcome?: AuditOutcome;
  actor?: string;
  limit?: number;
  offset?: number;
};

export const getDataAudit = (query: AuditQuery, signal?: AbortSignal) =>
  request<DataAuditPage>(`/api/audit/changes${buildQuery(query)}`, { signal });

export const getActivity = (signal?: AbortSignal) =>
  request<ActivityRead>("/api/activity", { signal });

export type LogQuery = { level?: LogLevel; search?: string; limit?: number };

export const getServerLogs = (query: LogQuery, signal?: AbortSignal) =>
  request<ServerLogPage>(`/api/activity/logs${buildQuery(query)}`, { signal });

export type CombinedSelection = { batch_id?: string; run_ids?: string[] };

export const getCombinedReport = (selection: CombinedSelection, signal?: AbortSignal) =>
  request<CombinedReport>(`/api/reports/combined${buildQuery(selection)}`, { signal });

export const getForecastMetrics = (id: string, signal?: AbortSignal) =>
  request<ForecastMetricsResponse>(`/api/forecasts/${id}/metrics`, { signal });

export const getForecastPoints = (
  id: string,
  params: { start?: string; end?: string; series_id?: string } = {},
  signal?: AbortSignal,
) => request<ForecastPointsResponse>(`/api/forecasts/${id}/points${buildQuery(params)}`, { signal });

export const getForecastDiagnostics = (
  id: string,
  params: { series_id?: string } = {},
  signal?: AbortSignal,
) =>
  request<DiagnosticReport>(`/api/forecasts/${id}/diagnostics${buildQuery(params)}`, { signal });

export const getForecastSeries = (
  id: string,
  params: {
    sort?: SeriesSort;
    level?: number;
    parent_id?: string;
    search?: string;
    status?: SeriesStatus;
    limit?: number;
    offset?: number;
  } = {},
  signal?: AbortSignal,
) => request<SeriesResponse>(`/api/forecasts/${id}/series${buildQuery(params)}`, { signal });

export const getScorecard = (id: string, signal?: AbortSignal) =>
  request<Scorecard>(`/api/forecasts/${id}/score`, { signal });

export const scoreForecast = (id: string, datasetId?: string) =>
  request<Scorecard>(`/api/forecasts/${id}/score`, {
    method: "POST",
    body: JSON.stringify({ dataset_id: datasetId ?? null }),
  });

export const simulateScenario = (
  id: string,
  payload: {
    volume_multiplier: number;
    target_shift_pct: number;
    driver_multipliers?: Record<string, number>;
  },
) => request<ScenarioSimulation>(`/api/forecasts/${id}/simulate`, {
  method: "POST",
  body: JSON.stringify(payload),
}, LONG_REQUEST_TIMEOUT_MS);

export const listSavedScenarios = (id: string, signal?: AbortSignal) =>
  request<SavedScenario[]>(`/api/forecasts/${id}/scenarios`, { signal });

export const saveScenario = (
  id: string,
  payload: {
    name: string;
    description?: string | null;
    volume_multiplier: number;
    target_shift_pct: number;
    driver_multipliers?: Record<string, number>;
  },
) => request<SavedScenario>(`/api/forecasts/${id}/scenarios`, {
  method: "POST",
  body: JSON.stringify(payload),
}, LONG_REQUEST_TIMEOUT_MS);

export const deleteSavedScenario = (runId: string, scenarioId: string) =>
  request<void>(`/api/forecasts/${runId}/scenarios/${scenarioId}`, { method: "DELETE" });

export const compareForecastRuns = (
  leftRunId: string,
  rightRunId: string,
  signal?: AbortSignal,
) => request<RunComparison>(
  `/api/forecasts/compare${buildQuery({
    left_run_id: leftRunId,
    right_run_id: rightRunId,
  })}`,
  { signal },
);

export const getWorkspaces = (signal?: AbortSignal) =>
  request<Workspace[]>("/api/workspaces", { signal });

export const getForecastMonitoring = (signal?: AbortSignal) =>
  request<ForecastMonitoring>("/api/forecasts/monitoring", { signal });

export function forecastEventsUrl(id: string, token?: string | null): string {
  return `${API_BASE_URL}/api/forecasts/${id}/events${buildQuery({
    access_token: token,
    workspace_id: chosenWorkspace(),
  })}`;
}

export function accessEventsUrl(token?: string | null): string {
  const base = `${API_BASE_URL}/api/auth/events`;
  return token ? `${base}?access_token=${encodeURIComponent(token)}` : base;
}

export const getSummary = (filters: DashboardFilters, signal?: AbortSignal) =>
  request<DashboardSummary>(`/api/dashboard/summary${buildQuery(filterParams(filters))}`, { signal });

export const getBreakdown = (filters: DashboardFilters, column: string, signal?: AbortSignal) =>
  request<BreakdownResponse>(
    `/api/dashboard/breakdown${buildQuery({ ...filterParams(filters), column })}`,
    { signal },
  );

export const getDrivers = (filters: DashboardFilters, signal?: AbortSignal) =>
  request<DriverResponse>(`/api/dashboard/drivers${buildQuery(filterParams(filters))}`, { signal });

export const getDecision = (filters: DashboardFilters, signal?: AbortSignal) =>
  request<DecisionResponse>(`/api/dashboard/decision${buildQuery(filterParams(filters))}`, {
    signal,
  });

export const getAccuracyReport = (runId: string, signal?: AbortSignal) =>
  request<AccuracyReport>(`/api/forecasts/${runId}/accuracy`, { signal });

export const getInsights = (filters: DashboardFilters, signal?: AbortSignal) =>
  request<InsightResponse>(`/api/insights${buildQuery(filterParams(filters))}`, { signal });

export const rewriteInsights = (runId: string | null, llm: LlmRunFields) =>
  request<InsightRewriteResponse>("/api/insights/rewrite", {
    method: "POST",
    body: JSON.stringify({ run_id: runId, ...llm }),
  });

export const plainInsights = (filters: DashboardFilters) =>
  request<InsightRewriteResponse>(`/api/insights/plain${buildQuery(filterParams(filters))}`, {
    method: "POST",
  });

export const checkLlm = (llm: LlmRunFields) =>
  request<LlmCheckResponse>("/api/insights/check", {
    method: "POST",
    body: JSON.stringify(llm),
  });

export const getLlmUsage = (days = 30, signal?: AbortSignal) =>
  request<LlmUsageResponse>(`/api/usage/llm${buildQuery({ days })}`, { signal });

function requestExport(path: string, format: ExportFormat) {
  const accept = format === "csv" ? "text/csv" : "application/pdf";
  return requestResponse(path, { headers: { Accept: accept } }, LONG_REQUEST_TIMEOUT_MS);
}

export const getForecastExport = (runId: string, format: ExportFormat) =>
  requestExport(`/api/exports/${runId}${buildQuery({ format })}`, format);

export const getCombinedExport = (selection: CombinedSelection, format: ExportFormat) =>
  requestExport(`/api/reports/combined/export${buildQuery({ ...selection, format })}`, format);
