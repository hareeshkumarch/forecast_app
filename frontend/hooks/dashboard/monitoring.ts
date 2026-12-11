"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { queryKeys } from "@/hooks/dashboard/keys";
import * as api from "@/lib/api";
import { errorMessage } from "@/lib/errors";
import { toast } from "@/stores/toast-store";

export function useForecastMonitoring() {
  return useQuery({
    queryKey: queryKeys.monitoring,
    queryFn: ({ signal }) => api.getForecastMonitoring(signal),
    refetchInterval: 30_000,
    refetchOnWindowFocus: "always",
  });
}

export function useRetryForecastRun() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: api.retryForecastRun,
    onSuccess: (run) => {
      void client.invalidateQueries({ queryKey: queryKeys.allRuns });
      void client.invalidateQueries({ queryKey: queryKeys.monitoring });
      toast.info("Retry started", `${run.name} is queued with the original configuration.`);
    },
    onError: (error: unknown) => toast.error("Could not retry the forecast", errorMessage(error)),
  });
}

export function useForecastPlans() {
  return useQuery({
    queryKey: queryKeys.plans,
    queryFn: ({ signal }) => api.listForecastPlans(signal),
    refetchInterval: 30_000,
  });
}

export function useCreateForecastPlan() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: api.createForecastPlan,
    onSuccess: (plan) => {
      toast.info("Forecast saved and started", `${plan.name} will repeat on its own from now on.`);
      void client.invalidateQueries({ queryKey: queryKeys.plans });
      void client.invalidateQueries({ queryKey: queryKeys.allRuns });
    },
    onError: (error: unknown) => toast.error("Could not save the forecast", errorMessage(error)),
  });
}

export function useUpdateForecastPlan() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...payload }: { id: string } & api.ForecastPlanChange) =>
      api.updateForecastPlan(id, payload),
    onSuccess: () => void client.invalidateQueries({ queryKey: queryKeys.plans }),
    onError: (error: unknown) => toast.error("Could not change the plan", errorMessage(error)),
  });
}

export function useRunForecastPlan() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: api.runForecastPlan,
    onSuccess: (run) => {
      toast.info("Forecast started", `${run.name} is fitting and backtesting candidates.`);
      void client.invalidateQueries({ queryKey: queryKeys.plans });
      void client.invalidateQueries({ queryKey: queryKeys.allRuns });
    },
    onError: (error: unknown) => toast.error("Could not run the plan", errorMessage(error)),
  });
}

export function useDeleteForecastPlan() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: api.deleteForecastPlan,
    onSuccess: () => {
      toast.success("Plan deleted", "Forecasts it already made are kept.");
      void client.invalidateQueries({ queryKey: queryKeys.plans });
    },
    onError: (error: unknown) => toast.error("Could not delete the plan", errorMessage(error)),
  });
}

export function useAlerts() {
  return useQuery({
    queryKey: queryKeys.alerts,
    queryFn: ({ signal }) => api.listAlerts(signal),
    refetchInterval: 30_000,
  });
}

export function useAcknowledgeAlert() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: api.acknowledgeAlert,
    onSuccess: () => void client.invalidateQueries({ queryKey: queryKeys.alerts }),
    onError: (error: unknown) => toast.error("Could not acknowledge the alert", errorMessage(error)),
  });
}
