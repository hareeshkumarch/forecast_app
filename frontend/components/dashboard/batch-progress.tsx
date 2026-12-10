"use client";

import { Download, FileText } from "lucide-react";

import { Badge, Button, Skeleton } from "@/components/ui/primitives";
import { downloadCombinedExport } from "@/hooks/use-dashboard";
import { humanizeModel } from "@/lib/format";
import type { BatchMeasureState, ForecastBatch } from "@/types/api";

const STATE_COPY: Record<ForecastBatch["state"], string> = {
  running: "Forecasting each measure. Each one finishes on its own and appears under its name.",
  completed: "Every measure finished. Each is a run of its own to score and export.",
  partial: "Some measures failed. The finished ones are ready; retry the rest.",
  failed: "Every measure failed. Retry them, or change the settings and run again.",
};

export function BatchProgress({ batch }: { batch: ForecastBatch | undefined }) {
  if (!batch) {
    return (
      <div className="space-y-2">
        <Skeleton className="h-5 w-2/3" />
        <Skeleton className="h-16 w-full" />
      </div>
    );
  }

  const { counts } = batch;

  return (
    <div className="space-y-3">
      <div>
        <p className="text-body font-medium text-text-primary">{batch.name}</p>
        <p className="text-caption text-text-muted">
          {counts.completed} of {counts.all} finished
          {counts.failed ? ` · ${counts.failed} failed` : ""}
          {counts.active ? ` · ${counts.active} running` : ""}. {STATE_COPY[batch.state]}
        </p>
      </div>
      <ul className="divide-y divide-border rounded-card border border-border">
        {batch.measures.map((measure) => (
          <MeasureRow key={measure.target_column} measure={measure} />
        ))}
      </ul>
      {counts.completed > 0 ? (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-caption text-text-muted">
            Combined report of the finished measures:
          </span>
          <Button
            size="sm"
            icon={Download}
            onClick={() => downloadCombinedExport({ batch_id: batch.id }, "csv")}
          >
            CSV
          </Button>
          <Button
            size="sm"
            icon={FileText}
            onClick={() => downloadCombinedExport({ batch_id: batch.id }, "pdf")}
          >
            PDF
          </Button>
        </div>
      ) : null}
    </div>
  );
}

function MeasureRow({ measure }: { measure: BatchMeasureState }) {
  const run = measure.run;
  const status = run?.status ?? "pending";
  const percent = Math.round((run?.progress ?? 0) * 100);
  const tone =
    status === "completed"
      ? "positive"
      : status === "failed"
        ? "negative"
        : status === "running"
          ? "accent"
          : "neutral";

  return (
    <li className="space-y-1.5 px-3 py-2.5">
      <div className="flex items-center justify-between gap-3">
        <span className="min-w-0 truncate text-meta font-medium text-text-primary">
          {measure.target_column}
          {measure.unit ? <span className="text-text-muted"> · {measure.unit}</span> : null}
        </span>
        <Badge tone={tone}>{status === "running" ? `${percent}%` : status}</Badge>
      </div>
      {status === "running" || status === "pending" ? (
        <div
          className="h-1 w-full overflow-hidden rounded-none bg-surface-muted"
          role="progressbar"
          aria-label={`${measure.target_column} progress`}
          aria-valuenow={percent}
          aria-valuemin={0}
          aria-valuemax={100}
        >
          <div
            className="h-full rounded-none bg-accent transition-[width] duration-300"
            style={{ width: `${Math.max(percent, 3)}%` }}
          />
        </div>
      ) : null}
      <p className="text-caption text-text-muted">
        {measure.aggregation
          ? `Repeated dates combined by ${measure.aggregation}`
          : "Default aggregation"}
        {measure.attempts > 1 ? ` · attempt ${measure.attempts}` : ""}
        {run?.selected_model && status === "completed"
          ? ` · ${humanizeModel(run.selected_model)}`
          : ""}
      </p>
      {status === "failed" && run?.error_message ? (
        <p className="text-caption text-negative">{run.error_message}</p>
      ) : null}
    </li>
  );
}
