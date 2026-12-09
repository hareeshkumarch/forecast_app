"use client";

import { Download, FileText, Layers, X } from "lucide-react";

import { Badge, Button, Card, ErrorState, Skeleton } from "@/components/ui/primitives";
import { downloadCombinedExport, useCombinedReport } from "@/hooks/use-dashboard";
import type { CombinedSelection } from "@/lib/api";
import { humanizeKey } from "@/lib/format";
import type { CombinedInclusion, CombinedReport } from "@/types/api";

export const COMBINE_LIMIT = 8;

const INCLUSION_TONE: Record<CombinedInclusion, "positive" | "warning" | "negative"> = {
  included: "positive",
  incomplete: "warning",
  incompatible: "negative",
};

const INCLUSION_LABEL: Record<CombinedInclusion, string> = {
  included: "Included",
  incomplete: "Not finished",
  incompatible: "Left out",
};

function describe(report: CombinedReport): string {
  const included = report.measures.filter((measure) => measure.inclusion === "included").length;
  const grain = report.group_by.length > 0 ? report.group_by.join(" and ") : "one overall total";
  const step = report.frequency
    ? `${humanizeKey(report.frequency)} · broken down by ${grain} · `
    : "";
  return `${step}${included} of ${report.measures.length} measures included`;
}

export function CombinedReportPanel({
  selection,
  onClear,
}: {
  selection: CombinedSelection;
  onClear: () => void;
}) {
  const ready = Boolean(selection.batch_id) || (selection.run_ids?.length ?? 0) >= 2;
  const { data, isLoading, isError, error, refetch } = useCombinedReport(ready ? selection : null);
  const excluded = data?.measures.some((measure) => measure.inclusion !== "included") ?? false;

  return (
    <Card className="mt-3 p-4">
      <section aria-label="Combined report">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            <h2 className="flex items-center gap-1.5 text-subhead font-semibold text-text-primary">
              <Layers className="h-4 w-4 text-accent" aria-hidden />
              {data && ready ? data.title : "Combined report"}
            </h2>
            <p className="mt-0.5 text-caption text-text-muted">
              {!ready
                ? "Pick at least one more run to combine. Each measure keeps its own unit."
                : data
                  ? describe(data)
                  : "Checking which runs line up…"}
            </p>
          </div>
          <Button size="sm" variant="ghost" icon={X} onClick={onClear}>
            Clear
          </Button>
        </div>

        {ready && isLoading ? (
          <div className="mt-3 space-y-2" aria-hidden>
            <Skeleton className="h-10 w-full" />
            <Skeleton className="h-10 w-full" />
          </div>
        ) : ready && isError ? (
          <div className="mt-3">
            <ErrorState error={error} onRetry={() => void refetch()} />
          </div>
        ) : ready && data ? (
          <>
            <ul className="mt-3 divide-y divide-border rounded-card border border-border">
              {data.measures.map((measure, index) => (
                <li
                  key={`${measure.run_id ?? measure.measure}-${index}`}
                  className="flex flex-wrap items-start justify-between gap-2 px-3 py-2.5"
                >
                  <div className="min-w-0">
                    <p className="truncate text-meta font-medium text-text-primary">
                      {measure.label}
                    </p>
                    <p className="text-caption text-text-muted">
                      {measure.run_name ? `${measure.run_name} · ` : ""}
                      {measure.reason ?? measure.validation?.summary ?? "Not validated"}
                    </p>
                  </div>
                  <Badge tone={INCLUSION_TONE[measure.inclusion]}>
                    {INCLUSION_LABEL[measure.inclusion]}
                  </Badge>
                </li>
              ))}
            </ul>
            {excluded ? (
              <p className="mt-2 text-caption text-text-muted">
                Runs left out are listed in both exports with the reason, so the gap is visible
                to whoever reads them.
              </p>
            ) : null}
            <div className="mt-3 flex flex-wrap gap-2">
              <Button
                size="sm"
                variant="primary"
                icon={Download}
                disabled={!data.exportable}
                onClick={() => downloadCombinedExport(selection, "csv")}
              >
                Combined CSV
              </Button>
              <Button
                size="sm"
                icon={FileText}
                disabled={!data.exportable}
                onClick={() => downloadCombinedExport(selection, "pdf")}
              >
                Combined PDF
              </Button>
            </div>
          </>
        ) : null}
      </section>
    </Card>
  );
}
