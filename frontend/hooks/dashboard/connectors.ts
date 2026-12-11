"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { queryKeys } from "@/hooks/dashboard/keys";
import * as api from "@/lib/api";
import { errorMessage } from "@/lib/errors";
import { toast } from "@/stores/toast-store";
import type { SyncAttempt, SyncOutcome } from "@/types/api";

export function useConnectors() {
  return useQuery({
    queryKey: queryKeys.connectors,
    queryFn: ({ signal }) => api.listConnectors(signal),
  });
}

export function useConnectorTypes() {
  return useQuery({
    queryKey: queryKeys.connectorTypes,
    queryFn: ({ signal }) => api.listConnectorTypes(signal),

    staleTime: Infinity,
  });
}

export function useConnectorSchemas(id: string | null) {
  return useQuery({
    queryKey: queryKeys.connectorSchemas(id ?? "none"),
    queryFn: ({ signal }) => api.listConnectorSchemas(id as string, signal),
    enabled: Boolean(id),
    retry: false,
  });
}

export function useTestConnector() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: api.testConnector,

    onSettled: (_data, _error, variables) => {
      if (variables.connector_id) {
        void client.invalidateQueries({ queryKey: queryKeys.connectors });
      }
    },
  });
}

export function useCreateConnector() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: api.createConnector,
    onSuccess: (connector) => {
      toast.success(`${connector.name} saved`, "Credentials are encrypted before storage.");
      void client.invalidateQueries({ queryKey: queryKeys.connectors });
    },
    onError: (error: unknown) => toast.error("Could not save the connector", errorMessage(error)),
  });
}

export function useUpdateConnector() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...payload }: { id: string } & Parameters<typeof api.updateConnector>[1]) =>
      api.updateConnector(id, payload),
    onSuccess: (connector) => {
      toast.success(`${connector.name} updated`, "Test it to confirm the new details work.");
      void client.invalidateQueries({ queryKey: queryKeys.connectors });
    },
    onError: (error: unknown) => toast.error("Could not update the connector", errorMessage(error)),
  });
}

export function useDeleteConnector() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: api.deleteConnector,
    onSuccess: () => {
      toast.success("Connector removed", "Data already imported through it is untouched.");
      void client.invalidateQueries({ queryKey: queryKeys.connectors });
    },
    onError: (error: unknown) => toast.error("Could not remove the connector", errorMessage(error)),
  });
}

export function useConnectorSyncs() {
  return useQuery({
    queryKey: queryKeys.connectorSyncs,
    queryFn: ({ signal }) => api.listConnectorSyncs(signal),
    refetchInterval: 30_000,
  });
}

export function useSyncAttempts(id: string | null) {
  return useQuery({
    queryKey: queryKeys.syncAttempts(id ?? "none"),
    queryFn: ({ signal }) => api.listSyncAttempts(id as string, signal),
    enabled: Boolean(id),
  });
}

const SYNC_OUTCOME_TOASTS: Record<SyncOutcome, (attempt: SyncAttempt) => void> = {
  published: (attempt) =>
    toast.success(
      "New version published",
      `${attempt.rows_fetched.toLocaleString()} rows fetched; ${(attempt.rows_total ?? 0).toLocaleString()} in the dataset.`,
    ),
  unchanged: () => toast.info("Already up to date", "The source had nothing new."),
  needs_review: (attempt) => toast.error("The source changed shape", attempt.message ?? undefined),
  failed: (attempt) => toast.error("Sync failed", attempt.message ?? undefined),
};

export function useRunConnectorSync() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...payload }: { id: string } & Parameters<typeof api.runConnectorSync>[1]) =>
      api.runConnectorSync(id, payload),
    onSuccess: (attempt) => {
      SYNC_OUTCOME_TOASTS[attempt.outcome](attempt);
      void client.invalidateQueries({ queryKey: queryKeys.connectorSyncs });
      if (attempt.outcome === "published") {
        void client.invalidateQueries({ queryKey: queryKeys.allDatasets });
      }
    },
    onError: (error: unknown) => toast.error("Could not start the sync", errorMessage(error)),
  });
}

export function useUpdateConnectorSync() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...payload }: { id: string } & Parameters<typeof api.updateConnectorSync>[1]) =>
      api.updateConnectorSync(id, payload),
    onSuccess: () => void client.invalidateQueries({ queryKey: queryKeys.connectorSyncs }),
    onError: (error: unknown) => toast.error("Could not change the sync", errorMessage(error)),
  });
}

export function useStopConnectorSync() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: api.stopConnectorSync,
    onSuccess: () => {
      toast.success("Sync stopped", "The dataset and its versions are kept.");
      void client.invalidateQueries({ queryKey: queryKeys.connectorSyncs });
    },
    onError: (error: unknown) => toast.error("Could not stop the sync", errorMessage(error)),
  });
}

export function useImportFromConnector() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...payload }: { id: string } & Parameters<typeof api.importFromConnector>[1]) =>
      api.importFromConnector(id, payload),
    onSuccess: (dataset) => {
      toast.success(
        `Imported ${dataset.name}`,
        `${dataset.row_count.toLocaleString()} rows are ready to forecast.`,
      );
      void client.invalidateQueries({ queryKey: queryKeys.allDatasets });
      void client.invalidateQueries({ queryKey: queryKeys.connectors });
    },
    onError: (error: unknown) => toast.error("Import failed", errorMessage(error)),
  });
}
