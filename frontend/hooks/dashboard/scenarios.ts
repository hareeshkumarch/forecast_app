"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { queryKeys } from "@/hooks/dashboard/keys";
import * as api from "@/lib/api";
import { errorMessage } from "@/lib/errors";
import { toast } from "@/stores/toast-store";
import type { SavedScenario } from "@/types/api";

export function useSavedScenarios(runId: string | null | undefined) {
  return useQuery({
    queryKey: queryKeys.scenarios(runId ?? "none"),
    queryFn: ({ signal }) => api.listSavedScenarios(runId as string, signal),
    enabled: Boolean(runId),
  });
}

export function useScenarioDrivers(runId: string | null | undefined) {
  return useQuery({
    queryKey: queryKeys.scenarioDrivers(runId ?? "none"),
    queryFn: ({ signal }) => api.getDrivers({
      runId: runId as string,
      start: null,
      end: null,
      view: "base",
    }, signal),
    enabled: Boolean(runId),
  });
}

export function useSimulateScenario() {
  return useMutation({
    mutationFn: ({ runId, ...payload }: {
      runId: string;
      volume_multiplier: number;
      target_shift_pct: number;
      driver_multipliers?: Record<string, number>;
    }) => api.simulateScenario(runId, payload),
    onError: (error: unknown) => toast.error("Could not simulate the scenario", errorMessage(error)),
  });
}

export function useSaveScenario() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ runId, ...payload }: {
      runId: string;
      name: string;
      description?: string | null;
      volume_multiplier: number;
      target_shift_pct: number;
      driver_multipliers?: Record<string, number>;
    }) => api.saveScenario(runId, payload),
    onSuccess: (scenario) => {
      client.setQueryData<SavedScenario[]>(queryKeys.scenarios(scenario.run_id), (current) => [
        scenario,
        ...(current ?? []).filter((item) => item.id !== scenario.id),
      ]);
      void client.invalidateQueries({ queryKey: queryKeys.scenarios(scenario.run_id) });
      toast.success("Scenario saved", `${scenario.name} is ready to compare and revisit.`);
    },
    onError: (error: unknown) => toast.error("Could not save the scenario", errorMessage(error)),
  });
}

export function useDeleteSavedScenario() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ runId, scenarioId }: { runId: string; scenarioId: string }) =>
      api.deleteSavedScenario(runId, scenarioId),
    onSuccess: (_result, variables) => {
      client.setQueryData<SavedScenario[]>(queryKeys.scenarios(variables.runId), (current) =>
        current?.filter((scenario) => scenario.id !== variables.scenarioId) ?? [],
      );
      void client.invalidateQueries({ queryKey: queryKeys.scenarios(variables.runId) });
      toast.success("Scenario removed");
    },
    onError: (error: unknown) => toast.error("Could not remove the scenario", errorMessage(error)),
  });
}
