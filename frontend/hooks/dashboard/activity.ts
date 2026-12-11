"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";

import { queryKeys } from "@/hooks/dashboard/keys";
import * as api from "@/lib/api";

export function useActivity() {
  return useQuery({
    queryKey: queryKeys.activity,
    queryFn: ({ signal }) => api.getActivity(signal),
    refetchInterval: 5_000,
  });
}

export function useServerLogs(query: api.LogQuery, live: boolean) {
  return useQuery({
    queryKey: queryKeys.serverLogs(query),
    queryFn: ({ signal }) => api.getServerLogs(query, signal),
    placeholderData: keepPreviousData,
    refetchInterval: live ? 3_000 : false,
  });
}
