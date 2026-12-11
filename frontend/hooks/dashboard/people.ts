"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { queryKeys } from "@/hooks/dashboard/keys";
import * as api from "@/lib/api";
import type { AccessRole, AccessStatus } from "@/types/api";

export function useCurrentUser() {
  return useQuery({
    queryKey: queryKeys.currentUser,
    queryFn: ({ signal }) => api.getCurrentUser(signal),
    staleTime: 60_000,
    retry: false,
    refetchInterval: 60_000,
    refetchOnWindowFocus: true,
  });
}

export function useManagedUsers(enabled: boolean) {
  return useQuery({
    queryKey: queryKeys.managedUsers,
    queryFn: ({ signal }) => api.getManagedUsers(signal),
    enabled,
    refetchInterval: 60_000,
    refetchOnWindowFocus: true,
  });
}

export function useUserDecision() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, status }: { id: string; status: AccessStatus }) =>
      api.decideOnUser(id, status),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.managedUsers });
      void client.invalidateQueries({ queryKey: queryKeys.currentUser });
    },
  });
}

export function useUserRole() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, role }: { id: string; role: AccessRole }) => api.setUserRole(id, role),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.managedUsers });
      void client.invalidateQueries({ queryKey: queryKeys.currentUser });
    },
  });
}

export function useBulkDecision() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ ids, status }: { ids: string[]; status: AccessStatus }) =>
      api.decideOnMany(ids, status),
    onSuccess: () => void client.invalidateQueries({ queryKey: queryKeys.managedUsers }),
  });
}

export function useBulkRemove() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (ids: string[]) => api.removeMany(ids),
    onSuccess: () => void client.invalidateQueries({ queryKey: queryKeys.managedUsers }),
  });
}

export function useRemovePerson() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.removePerson(id),
    onSuccess: () => void client.invalidateQueries({ queryKey: queryKeys.managedUsers }),
  });
}

export function useInvite() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (email: string) => api.invitePerson(email),
    onSuccess: () => void client.invalidateQueries({ queryKey: queryKeys.managedUsers }),
  });
}

export function useWorkspaces() {
  return useQuery({
    queryKey: queryKeys.workspaces,
    queryFn: ({ signal }) => api.getWorkspaces(signal),
    staleTime: 60_000,
  });
}
