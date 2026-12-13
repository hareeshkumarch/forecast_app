"use client";

import { Download, FileText } from "lucide-react";

import { Badge, Button, Skeleton } from "@/components/ui/primitives";
import { downloadCombinedExport } from "@/hooks/use-dashboard";
import { QUEUED_STAGES, STAGE_LABELS, queueLabel } from "@/hooks/use-forecast-progress";
import { humanizeModel } from "@/lib/format";
import { cn } from "@/lib/utils";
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
  const active = status === "running" || status === "pending";
  const queued = status === "pending" || (active && QUEUED_STAGES.has(run?.stage ?? ""));
  const cancelled = status === "failed" && run?.stage === "cancelled";
  const tone =
    status === "completed"
      ? "positive"
      : status === "failed"
        ? cancelled
          ? "neutral"
          : "negative"
        : queued
          ? "neutral"
          : "accent";
  const label =
    status === "completed"
      ? "Completed"
      : status === "failed"
        ? cancelled
          ? "Cancelled"
          : "Failed"
        : queued
          ? queueLabel(measure.queue_ahead)
          : `${percent}%`;
  const doing = !active
    ? null
    : queued
      ? "Starts when a model worker is free"
      : (STAGE_LABELS[run?.stage ?? ""] ?? run?.stage ?? null);

  return (
    <li className="space-y-1.5 px-3 py-2.5">
      <div className="flex items-center justify-between gap-3">
        <span className="min-w-0 truncate text-meta font-medium text-text-primary">
          {measure.target_column}
          {measure.unit ? <span className="text-text-muted"> · {measure.unit}</span> : null}
        </span>
        <Badge tone={tone}>{label}</Badge>
      </div>
      {active ? (
        <div
          className="h-1 w-full overflow-hidden rounded-none bg-surface-muted"
          role="progressbar"
          aria-label={`${measure.target_column} progress`}
          aria-valuenow={queued ? undefined : percent}
          aria-valuetext={queued ? label : undefined}
          aria-valuemin={0}
          aria-valuemax={100}
        >
          <div
            className={cn(
              "h-full rounded-none bg-accent transition-[width] duration-300",
              queued && "animate-queue-stripe bg-queue-stripe bg-stripe opacity-60",
            )}
            style={{ width: queued ? "100%" : `${Math.max(percent, 3)}%` }}
          />
        </div>
      ) : null}
      <p className="text-caption text-text-muted">
        {doing ? `${doing} · ` : ""}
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
