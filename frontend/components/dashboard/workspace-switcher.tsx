"use client";

import { useEffect } from "react";

import { Select } from "@/components/ui/select";
import { useWorkspaces } from "@/hooks/use-dashboard";
import { ApiError } from "@/lib/api";
import { chooseWorkspace, chosenWorkspace } from "@/lib/workspace";

export function WorkspaceSwitcher() {
  const { data, error } = useWorkspaces();

  useEffect(() => {
    const lostAccess =
      error instanceof ApiError && error.status === 403 && "workspace_id" in error.detail;
    if (lostAccess && chosenWorkspace()) {
      chooseWorkspace(null);
      window.location.reload();
    }
  }, [error]);

  const current = data?.find((workspace) => workspace.current) ?? data?.[0];
  if (!data || data.length < 2 || !current) return null;

  return (
    <div className="px-3 pt-2">
      <Select
        value={current.id}
        onChange={(id) => {
          if (id === current.id) return;
          chooseWorkspace(id);
          window.location.assign("/dashboard");
        }}
        options={data.map((workspace) => ({ value: workspace.id, label: workspace.name }))}
        label="Workspace"
        className="w-full"
      />
    </div>
  );
}
