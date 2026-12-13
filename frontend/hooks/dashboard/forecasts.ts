"use client";

import {
  keepPreviousData,
  queryOptions,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import { queryKeys } from "@/hooks/dashboard/keys";
import * as api from "@/lib/api";
import { errorMessage } from "@/lib/errors";
import { toast } from "@/stores/toast-store";
import { useDashboardFilters } from "@/stores/ui-store";
import type { SeriesQuery } from "@/hooks/dashboard/keys";
import type { RunQuery } from "@/lib/api";
import type { DashboardFilters } from "@/types/api";

const ACTIVE_RUN_POLL_MS = 2_000;

export function useForecastRuns(query: RunQuery = {}) {
  return useQuery({
    queryKey: queryKeys.runs(query),
    queryFn: ({ signal }) => api.listForecastRuns(query, signal),

    refetchInterval: (result) => {
      const counts = result.state.data?.counts;
      return counts && counts.active > 0 ? ACTIVE_RUN_POLL_MS : false;
    },
    refetchOnWindowFocus: "always",
    placeholderData: keepPreviousData,
  });
}

export function useForecastRun(id: string | null) {
  return useQuery({
    queryKey: queryKeys.run(id ?? "none"),
    queryFn: ({ signal }) => api.getForecastRun(id as string, signal),
    enabled: Boolean(id),
    retry: false,
  });
}

export function forecastPointsOptions(runId: string, filters: DashboardFilters, seriesId?: string | null) {
  return queryOptions({
    queryKey: queryKeys.runPoints(runId, filters.start, filters.end, seriesId),
    queryFn: ({ signal }) =>
      api.getForecastPoints(runId, {
        ...(filters.start ? { start: filters.start } : {}),
        ...(filters.end ? { end: filters.end } : {}),
        ...(seriesId ? { series_id: seriesId } : {}),
      }, signal),
  });
}

export function useForecastPoints(runId: string | null | undefined, seriesId?: string | null) {
  const filters = useDashboardFilters();
  return useQuery({
    ...forecastPointsOptions(runId ?? "none", filters, seriesId),
    enabled: Boolean(runId),
    placeholderData: keepPreviousData,
  });
}

export function useForecastDiagnostics(
  runId: string | null | undefined,
  seriesId?: string | null,
) {
  return useQuery({
    queryKey: queryKeys.runDiagnostics(runId ?? "none", seriesId),
    queryFn: ({ signal }) =>
      api.getForecastDiagnostics(runId as string, seriesId ? { series_id: seriesId } : {}, signal),
    enabled: Boolean(runId),
    placeholderData: keepPreviousData,
  });
}

export function useForecastSeries(runId: string | null | undefined, query: SeriesQuery) {
  return useQuery({
    queryKey: queryKeys.runSeries(runId ?? "none", query),
    queryFn: ({ signal }) =>
      api.getForecastSeries(runId as string, {
        sort: query.sort,
        limit: query.limit,
        offset: query.offset,
        ...(query.level === undefined ? {} : { level: query.level }),
        ...(query.parentId ? { parent_id: query.parentId } : {}),
        ...(query.search ? { search: query.search } : {}),
        ...(query.status ? { status: query.status } : {}),
      }, signal),
    enabled: Boolean(runId),
    placeholderData: keepPreviousData,
  });
}

export function useForecastMetrics(runId: string | null | undefined) {
  return useQuery({
    queryKey: queryKeys.runMetrics(runId ?? "none"),
    queryFn: ({ signal }) => api.getForecastMetrics(runId as string, signal),
    enabled: Boolean(runId),
  });
}

export function useScorecard(runId: string | null | undefined) {
  return useQuery({
    queryKey: queryKeys.runScore(runId ?? "none"),
    queryFn: ({ signal }) => api.getScorecard(runId as string, signal),
    enabled: Boolean(runId),
  });
}

export function useScoreForecast(runId: string) {
  const client = useQueryClient();

  return useMutation({
    mutationFn: (datasetId?: string) => api.scoreForecast(runId, datasetId),
    onSuccess: (card) => {
      client.setQueryData(queryKeys.runScore(runId), card);
      void client.invalidateQueries({ queryKey: ["forecasts"] });
      const fed = card.lineage?.actuals?.dataset_id;
      if (fed) void client.invalidateQueries({ queryKey: queryKeys.actualsFeeds(fed) });
      toast.success(
        card.scored
          ? `Scored against ${card.source_dataset_name ?? "the latest data"}.`
          : "Nothing to score yet.",
        card.scored
          ? `${card.scored_periods} of ${card.horizon} periods graded.`
          : card.blocked_reason ?? undefined,
      );
    },
    onError: (error: unknown) => toast.error("Could not score this forecast", errorMessage(error)),
  });
}

export function useRunComparison(leftRunId: string | null, rightRunId: string | null) {
  return useQuery({
    queryKey: queryKeys.comparison(leftRunId ?? "none", rightRunId ?? "none"),
    queryFn: ({ signal }) => api.compareForecastRuns(leftRunId as string, rightRunId as string, signal),
    enabled: Boolean(leftRunId && rightRunId && leftRunId !== rightRunId),
  });
}

export function useStartForecast() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: api.startForecast,
    onSuccess: (run) => {
      toast.info("Forecast started", `${run.name} is fitting and backtesting candidates.`);
      void client.invalidateQueries({ queryKey: queryKeys.allRuns });
    },
    onError: (error: unknown) => toast.error("Could not start the forecast", errorMessage(error)),
  });
}

export function useStartForecastBatch() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: api.startForecastBatch,
    onSuccess: (batch) => {
      toast.info(
        "Forecasts started",
        `${batch.measures.length} measures are fitting under ${batch.name}.`,
      );
      void client.invalidateQueries({ queryKey: queryKeys.allRuns });
    },
    onError: (error: unknown) => toast.error("Could not start the forecasts", errorMessage(error)),
  });
}

export function useForecastBatch(id: string | null) {
  return useQuery({
    queryKey: queryKeys.batch(id ?? "none"),
    queryFn: ({ signal }) => api.getForecastBatch(id as string, signal),
    enabled: Boolean(id),
    refetchInterval: (query) => (query.state.data?.state === "running" ? 2_000 : false),
  });
}

export function useRetryForecastBatch() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: api.retryForecastBatch,
    onSuccess: (batch) => {
      client.setQueryData(queryKeys.batch(batch.id), batch);
      void client.invalidateQueries({ queryKey: queryKeys.allRuns });
    },
    onError: (error: unknown) => toast.error("Could not retry the batch", errorMessage(error)),
  });
}

export function useCancelForecastRun() {
  const client = useQueryClient();

  return useMutation({
    mutationFn: api.cancelForecastRun,
    onSuccess: (run) => {
      void client.invalidateQueries({ queryKey: queryKeys.allRuns });
      void client.invalidateQueries({ queryKey: queryKeys.run(run.id) });
    },
    onError: (error: unknown) => toast.error("Could not cancel the forecast", errorMessage(error)),
  });
}

export function useDeleteForecastRun() {
  const client = useQueryClient();

  return useMutation({
    mutationFn: api.deleteForecastRun,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.allRuns });
      void client.invalidateQueries({ queryKey: ["dashboard"] });
      void client.invalidateQueries({ queryKey: ["forecasts"] });
      toast.success("Forecast run cleared", "Its stored results and generated exports were removed.");
    },
    onError: (error: unknown) => toast.error("Could not clear the run", errorMessage(error)),
  });
}
