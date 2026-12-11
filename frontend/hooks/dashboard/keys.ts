"use client";

import type {
  AuditQuery,
  CombinedSelection,
  DatasetQuery,
  LogQuery,
  RunQuery,
} from "@/lib/api";
import type { DashboardFilters, SeriesSort, SeriesStatus } from "@/types/api";

export interface SeriesQuery {
  sort: SeriesSort;
  level?: number;
  parentId?: string;
  search?: string;
  status?: SeriesStatus;
  limit: number;
  offset: number;
}

function filterKey(filters: DashboardFilters) {
  return {
    runId: filters.runId ?? null,
    start: filters.start ?? null,
    end: filters.end ?? null,
    view: filters.view,
  };
}

export const queryKeys = {
  health: ["health"] as const,
  capabilities: ["capabilities"] as const,
  apiFeatures: ["api-features"] as const,
  currentUser: ["auth", "me"] as const,
  managedUsers: ["auth", "users"] as const,
  workspaces: ["workspaces"] as const,
  connectors: ["connectors"] as const,
  connectorTypes: ["connectors", "types"] as const,
  connectorSchemas: (id: string) => ["connectors", id, "schemas"] as const,
  connectorSyncs: ["connectors", "syncs"] as const,
  syncAttempts: (id: string) => ["connectors", "syncs", id, "attempts"] as const,
  datasets: (query: DatasetQuery = {}) => ["datasets", "list", query] as const,
  allDatasets: ["datasets"] as const,
  dataset: (id: string) => ["datasets", id] as const,
  datasetProfile: (id: string) => ["datasets", id, "profile"] as const,
  datasetMapping: (id: string) => ["datasets", id, "mapping"] as const,
  datasetQuality: (id: string, key: string) => ["datasets", id, "quality", key] as const,
  datasetCoverage: (id: string) => ["datasets", id, "coverage"] as const,
  datasetVersions: (id: string) => ["datasets", id, "versions"] as const,
  actualsFeeds: (id: string) => ["datasets", id, "actuals-feeds"] as const,
  datasetDrivers: (id: string) => ["datasets", id, "drivers"] as const,
  runs: (query: RunQuery = {}) => ["forecasts", "list", query] as const,
  allRuns: ["forecasts"] as const,
  run: (id: string) => ["forecasts", id] as const,
  batch: (id: string) => ["forecast-batches", id] as const,
  plans: ["forecast-plans"] as const,
  alerts: ["alerts"] as const,
  combinedReport: (selection: CombinedSelection) => ["combined-report", selection] as const,
  dataAudit: (query: AuditQuery) => ["audit", "changes", query] as const,
  runMetrics: (id: string) => ["forecasts", id, "metrics"] as const,
  runPoints: (id: string, start?: string | null, end?: string | null, seriesId?: string | null) =>
    ["forecasts", id, "points", start ?? null, end ?? null, seriesId ?? null] as const,
  runSeries: (id: string, query: SeriesQuery) => ["forecasts", id, "series", query] as const,
  runDiagnostics: (id: string, seriesId?: string | null) =>
    ["forecasts", id, "diagnostics", seriesId ?? null] as const,
  runScore: (id: string) => ["forecasts", id, "score"] as const,
  scenarios: (id: string) => ["forecasts", id, "scenarios"] as const,
  comparison: (left: string, right: string) => ["forecasts", "compare", left, right] as const,
  monitoring: ["forecasts", "monitoring"] as const,
  scenarioDrivers: (id: string) => ["forecasts", id, "scenario-drivers"] as const,
  summary: (f: DashboardFilters) => ["dashboard", "summary", filterKey(f)] as const,
  breakdown: (f: DashboardFilters, column: string) =>
    ["dashboard", "breakdown", column, filterKey(f)] as const,
  drivers: (f: DashboardFilters) => ["dashboard", "drivers", filterKey(f)] as const,
  decision: (f: DashboardFilters) => ["dashboard", "decision", filterKey(f)] as const,
  accuracyReport: (id: string) => ["forecasts", id, "accuracy"] as const,
  insights: (f: DashboardFilters) => ["dashboard", "insights", filterKey(f)] as const,
  llmUsage: (days: number) => ["usage", "llm", days] as const,
  activity: ["activity"] as const,
  serverLogs: (query: LogQuery) => ["activity", "logs", query] as const,
};
