"use client";

import {
  keepPreviousData,
  useIsFetching,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import { queryKeys } from "@/hooks/dashboard/keys";
import * as api from "@/lib/api";
import { ApiError } from "@/lib/api";
import { errorMessage } from "@/lib/errors";
import { setCurrencySymbol } from "@/lib/format";
import { llmRunFields, loadLlmConfig, type LlmConfig } from "@/lib/llm-config";
import { toast } from "@/stores/toast-store";
import { useDashboardFilters, useUiStore } from "@/stores/ui-store";
import type { ApiFeatures } from "@/types/api";

export function useHealth() {
  return useQuery({
    queryKey: queryKeys.health,
    queryFn: ({ signal }) => api.getHealth(signal),
    refetchInterval: 60_000,
  });
}

export function useCapabilities() {
  return useQuery({
    queryKey: queryKeys.capabilities,
    queryFn: ({ signal }) => api.getCapabilities(signal),
    staleTime: Infinity,
    gcTime: Infinity,
    refetchOnWindowFocus: false,
  });
}

export function useApiFeatures(): ApiFeatures {
  const { data } = useQuery({
    queryKey: queryKeys.apiFeatures,
    queryFn: ({ signal }) => api.getApiFeatures(signal),
    staleTime: Infinity,
    gcTime: Infinity,
    refetchOnWindowFocus: false,
    retry: 1,
  });

  return data ?? { seriesStatusFilter: true, datasetCoverage: true };
}

export function useSummary({ retainData = false }: { retainData?: boolean } = {}) {
  const filters = useDashboardFilters();
  return useQuery({
    queryKey: queryKeys.summary(filters),
    placeholderData: retainData ? keepPreviousData : undefined,
    queryFn: async ({ signal }) => {
      try {
        const summary = await api.getSummary(filters, signal);
        setCurrencySymbol(summary.currency_symbol);
        return summary;
      } catch (error) {
        if (error instanceof ApiError && error.status === 404 && filters.runId) {
          useUiStore.getState().setRunId(null);
        }
        throw error;
      }
    },
  });
}

const LIVE_PREFIXES = new Set(["dashboard", "forecasts"]);

export function useDashboardRefresh() {
  const refresh = useRefreshDashboard();
  const inFlight = useIsFetching({
    predicate: (query) => LIVE_PREFIXES.has(String(query.queryKey[0])),
  });

  const { dataUpdatedAt } = useSummary();

  return { isFetching: inFlight > 0, updatedAt: dataUpdatedAt, refresh };
}

export function useRefreshDashboard() {
  const client = useQueryClient();
  return () => {
    void client.invalidateQueries({ queryKey: ["dashboard"] });
    void client.invalidateQueries({ queryKey: queryKeys.allRuns });
    void client.invalidateQueries({ queryKey: ["forecasts"] });
  };
}

export function useBreakdown(column: string | null) {
  const filters = useDashboardFilters();
  return useQuery({
    queryKey: queryKeys.breakdown(filters, column ?? "none"),
    queryFn: ({ signal }) => api.getBreakdown(filters, column as string, signal),
    enabled: Boolean(column),
    placeholderData: keepPreviousData,
  });
}

export function useDrivers() {
  const filters = useDashboardFilters();
  return useQuery({
    queryKey: queryKeys.drivers(filters),
    queryFn: ({ signal }) => api.getDrivers(filters, signal),
  });
}

export function useDecision() {
  const filters = useDashboardFilters();
  return useQuery({
    queryKey: queryKeys.decision(filters),
    queryFn: ({ signal }) => api.getDecision(filters, signal),
  });
}

export function useAccuracyReport(runId: string | null) {
  return useQuery({
    queryKey: queryKeys.accuracyReport(runId ?? "none"),
    queryFn: ({ signal }) => api.getAccuracyReport(runId as string, signal),
    enabled: Boolean(runId),
  });
}

export function useInsights() {
  const filters = useDashboardFilters();
  return useQuery({
    queryKey: queryKeys.insights(filters),
    queryFn: ({ signal }) => api.getInsights(filters, signal),
  });
}

export function useRewriteInsights() {
  const client = useQueryClient();
  const filters = useDashboardFilters();

  return useMutation({
    mutationFn: () => api.rewriteInsights(filters.runId ?? null, llmRunFields(loadLlmConfig())),
    onSuccess: (result) => {
      client.setQueryData(queryKeys.insights(filters), {
        run_id: result.run_id,
        items: result.items,
      });
      if (result.rewritten > 0) {
        toast.success("Insights rewritten", result.summary);
      } else {
        toast.info("Insights left as they were", result.summary);
      }
    },
    onError: (error: unknown) =>
      toast.error("Could not rewrite the insights", errorMessage(error)),
  });
}

export function usePlainInsights() {
  const client = useQueryClient();
  const filters = useDashboardFilters();

  return useMutation({
    mutationFn: () => api.plainInsights(filters),
    onSuccess: (result) => {
      client.setQueryData(queryKeys.insights(filters), {
        run_id: result.run_id,
        items: result.items,
      });
      toast.success("Back to plain wording", result.summary);
    },
    onError: (error: unknown) => toast.error("Could not restore the wording", errorMessage(error)),
  });
}

export function useCheckLlm() {
  return useMutation({
    mutationFn: (config: LlmConfig) => api.checkLlm(llmRunFields(config)),
    onError: (error: unknown) => toast.error("Could not reach the provider", errorMessage(error)),
  });
}

export function useLlmUsage(days = 30) {
  return useQuery({
    queryKey: queryKeys.llmUsage(days),
    queryFn: ({ signal }) => api.getLlmUsage(days, signal),
    refetchInterval: 30_000,

    placeholderData: keepPreviousData,
  });
}
