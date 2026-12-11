"use client";

import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import { queryKeys } from "@/hooks/dashboard/keys";
import * as api from "@/lib/api";
import { errorMessage } from "@/lib/errors";
import { toast } from "@/stores/toast-store";
import type { AuditQuery, DatasetQuery } from "@/lib/api";
import type {
  ForecastFrequency,
  GapFill,
  MappingAccept,
  MeasureAggregation,
} from "@/types/api";

export const PICKER_LIMIT = 50;

export function useDatasets(query: DatasetQuery = {}) {
  return useQuery({
    queryKey: queryKeys.datasets(query),
    queryFn: ({ signal }) => api.listDatasets(query, signal),
    placeholderData: keepPreviousData,
  });
}

export function useDataset(id: string | null | undefined) {
  return useQuery({
    queryKey: queryKeys.dataset(id ?? "none"),
    queryFn: ({ signal }) => api.getDataset(id as string, signal),
    enabled: Boolean(id),
  });
}

export function useDatasetProfile(id: string | null | undefined) {
  return useQuery({
    queryKey: queryKeys.datasetProfile(id ?? "none"),
    queryFn: ({ signal }) => api.getDatasetProfile(id as string, signal),
    enabled: Boolean(id),
  });
}

export function useDatasetMapping(id: string | null | undefined) {
  return useQuery({
    queryKey: queryKeys.datasetMapping(id ?? "none"),
    queryFn: ({ signal }) => api.getDatasetMapping(id as string, signal),
    enabled: Boolean(id),
    retry: false,
  });
}

export function useDatasetQuality(
  id: string | null,
  params: {
    time_column: string | null;
    target_column: string | null;
    frequency: ForecastFrequency;
    aggregation: MeasureAggregation;
    gap_fill: GapFill;
    group_by: string[];
    max_series: number;
  },
) {
  const ready = Boolean(id && params.time_column && params.target_column);
  const key = [
    params.time_column,
    params.target_column,
    params.frequency,
    params.aggregation,
    params.gap_fill,
    params.group_by.join(","),
    params.max_series,
  ].join("|");

  return useQuery({
    queryKey: queryKeys.datasetQuality(id ?? "none", key),
    queryFn: ({ signal }) =>
      api.getDatasetQuality(id as string, {
        time_column: params.time_column as string,
        target_column: params.target_column as string,
        frequency: params.frequency,
        aggregation: params.aggregation,
        gap_fill: params.gap_fill,
        group_by: params.group_by,
        max_series: params.max_series,
      }, signal),
    enabled: ready,
    retry: false,
  });
}

export function useDatasetVersions(datasetId: string | null | undefined) {
  return useQuery({
    queryKey: queryKeys.datasetVersions(datasetId ?? "none"),
    queryFn: ({ signal }) => api.getDatasetVersions(datasetId as string, signal),
    enabled: Boolean(datasetId),
  });
}

export function useActualsFeeds(datasetId: string | null | undefined) {
  return useQuery({
    queryKey: queryKeys.actualsFeeds(datasetId ?? "none"),
    queryFn: ({ signal }) => api.getActualsFeeds(datasetId as string, signal),
    enabled: Boolean(datasetId),
  });
}

export function useDatasetDrivers(datasetId: string | null | undefined) {
  return useQuery({
    queryKey: queryKeys.datasetDrivers(datasetId ?? "none"),
    queryFn: ({ signal }) => api.getDatasetDrivers(datasetId as string, signal),
    enabled: Boolean(datasetId),
  });
}

export function useDatasetCoverage(datasetId: string | null | undefined) {
  return useQuery({
    queryKey: queryKeys.datasetCoverage(datasetId ?? "none"),
    queryFn: ({ signal }) => api.getDatasetCoverage(datasetId as string, {}, signal),
    enabled: Boolean(datasetId),
  });
}

export function useUploadDataset() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({
      file,
      name,
      dateOrder,
    }: {
      file: File;
      name?: string;
      dateOrder?: api.DateOrder;
    }) => api.uploadDataset(file, name, dateOrder),
    onSuccess: (response) => {
      toast.success(
        "Dataset profiled",
        `${response.profile.row_count.toLocaleString()} rows, ${response.profile.column_count} columns.`,
      );
      void client.invalidateQueries({ queryKey: queryKeys.allDatasets });
    },
    onError: (error: unknown) => toast.error("Upload failed", errorMessage(error)),
  });
}

export function useConfigureDataset() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({
      id,
      ...payload
    }: {
      id: string;
      time_column: string;
      target_column: string;
      frequency: ForecastFrequency;
      horizon: number;
      name?: string;
    }) => api.configureDataset(id, payload),
    onSuccess: (dataset) => {
      void client.invalidateQueries({ queryKey: queryKeys.allDatasets });
      void client.invalidateQueries({ queryKey: queryKeys.dataset(dataset.id) });
    },
  });
}

export function useAcceptMapping() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...payload }: MappingAccept & { id: string }) =>
      api.acceptDatasetMapping(id, payload),
    onSuccess: (proposal) => {
      void client.invalidateQueries({ queryKey: queryKeys.dataset(proposal.dataset_id) });
      void client.invalidateQueries({ queryKey: queryKeys.datasetMapping(proposal.dataset_id) });
    },
  });
}

export function useDeleteDataset() {
  const client = useQueryClient();

  return useMutation({
    mutationFn: api.deleteDataset,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.allDatasets });
      void client.invalidateQueries({ queryKey: queryKeys.allRuns });
      void client.invalidateQueries({ queryKey: ["forecasts"] });
      void client.invalidateQueries({ queryKey: ["dashboard"] });
      toast.success("File removed", "The upload and anything forecast from it were deleted.");
    },
    onError: (error: unknown) => {
      if (api.datasetDependents(error)) return;
      toast.error("Could not remove the file", errorMessage(error));
    },
  });
}

export function useDataAudit(query: AuditQuery) {
  return useQuery({
    queryKey: queryKeys.dataAudit(query),
    queryFn: ({ signal }) => api.getDataAudit(query, signal),
    placeholderData: keepPreviousData,
  });
}
