"use client";

import { useQuery } from "@tanstack/react-query";

import { queryKeys } from "@/hooks/dashboard/keys";
import * as api from "@/lib/api";
import { errorMessage } from "@/lib/errors";
import { toast } from "@/stores/toast-store";
import type { CombinedSelection } from "@/lib/api";
import type { ExportFormat } from "@/types/api";

export function useCombinedReport(selection: CombinedSelection | null) {
  return useQuery({
    queryKey: queryKeys.combinedReport(selection ?? {}),
    queryFn: ({ signal }) => api.getCombinedReport(selection as CombinedSelection, signal),
    enabled: selection !== null,
  });
}

export function downloadExport(runId: string, format: ExportFormat): void {
  void downloadAttachment(() => api.getForecastExport(runId, format), `forecast-${runId}`, format);
}

export function downloadCombinedExport(selection: CombinedSelection, format: ExportFormat): void {
  void downloadAttachment(() => api.getCombinedExport(selection, format), "combined-forecast", format);
}

function attachmentName(disposition: string | null): string | undefined {
  if (!disposition) return undefined;
  const encoded = disposition.match(/(?:^|;)\s*filename\*=UTF-8''([^;]+)/i)?.[1]?.trim();
  if (encoded) {
    try {
      return decodeURIComponent(encoded);
    } catch {
    }
  }
  const plain = disposition.match(/(?:^|;)\s*filename\s*=\s*(?:"([^"]*)"|([^;]+))/i);
  return plain?.[1] || plain?.[2]?.trim();
}

async function downloadAttachment(request: () => Promise<Response>, filename: string, format: ExportFormat) {
  try {
    const response = await request();
    const blob = await response.blob();
    const link = document.createElement("a");
    const url = URL.createObjectURL(blob);
    link.href = url;
    link.download = attachmentName(response.headers.get("Content-Disposition")) ?? `${filename}.${format}`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1_000);
  } catch (error) {
    toast.action(
      "error",
      `Couldn't export ${format.toUpperCase()}`,
      { label: "Retry", onClick: () => void downloadAttachment(request, filename, format) },
      errorMessage(error),
    );
  }
}
