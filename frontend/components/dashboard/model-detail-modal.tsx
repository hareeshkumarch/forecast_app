"use client";

import { Check, X } from "lucide-react";

import { metricName } from "@/components/diagnostics/metric-labels";
import { Modal } from "@/components/ui/modal";
import { Badge, ErrorState, Skeleton } from "@/components/ui/primitives";
import { useForecastMetrics, useSummary } from "@/hooks/use-dashboard";
import { formatCompact, formatMetric, humanizeModel } from "@/lib/format";
import { periodsAgo } from "@/lib/periods";
import { cn } from "@/lib/utils";
import { useUiStore } from "@/stores/ui-store";
import type { ForecastFrequency, ModelCandidate } from "@/types/api";

function formatScore(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return "—";
  return value.toFixed(3);
}

export function ModelDetailModal() {
  const modal = useUiStore((state) => state.modal);
  const closeModal = useUiStore((state) => state.closeModal);
  const open = modal === "model-detail";

  const { data: summary } = useSummary();
  const runId = summary?.run_id ?? null;
  const { data, isLoading, isError, error, refetch } = useForecastMetrics(open ? runId : null);

  return (
    <Modal
      open={open}
      onClose={closeModal}
      title="Model selection"
      description={summary?.run_name ?? undefined}
      size="lg"
    >
      {isLoading ? (
        <div className="space-y-3" aria-hidden>
          <Skeleton className="h-16 w-full" />
          <Skeleton className="h-32 w-full" />
        </div>
      ) : isError ? (
        <ErrorState error={error} onRetry={() => void refetch()} />
      ) : !data ? (
        <p className="text-caption text-text-muted">
          Run a forecast to see how its model was chosen.
        </p>
      ) : (
        <div className="space-y-4">
          <div className="rounded-card border border-accent-border bg-accent-soft px-3 py-2.5">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone="accent">{humanizeModel(data.selected_model)}</Badge>
              <span className="text-caption text-text-muted">Scored by {data.scoring_rule}</span>
            </div>
            {data.selection_rationale ? (
              <p className="mt-1.5 text-caption text-text-primary">
                {data.selection_rationale}
              </p>
            ) : null}
          </div>

          {data.metrics.length > 0 ? (
            <section>
              <h3 className="eyebrow">Accuracy of the selected model</h3>
              {data.validation_scope || data.validated_horizon ? (
                <p className="mt-1 text-caption text-text-muted">
                  {data.validation_scope ??
                    `Backtested over all ${data.horizon} steps this run forecasts.`}
                </p>
              ) : null}
              <dl className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3">
                {data.metrics.map((metric) => (
                  <div
                    key={metric.name}
                    className="rounded-card border border-border bg-surface-muted px-2.5 py-2"
                  >
                    <dt className="truncate text-caption text-text-muted" title={metricName(metric.name)}>
                      {metricName(metric.name)}
                    </dt>
                    <dd className="mt-0.5 text-subhead font-semibold text-text-primary num">
                      {formatMetric(metric.value, metric.unit)}
                    </dd>
                  </div>
                ))}
              </dl>
            </section>
          ) : null}

          <section>
            <h3 className="eyebrow">Candidates</h3>
            <div className="scroll-thin relative mt-2 overflow-x-auto rounded-card border border-border">
              <table className="w-full min-w-[520px] border-collapse">
                <thead>
                  <tr className="border-b border-border bg-surface-muted">
                    <th className="table-header px-3 py-1.5 text-left font-medium">Model</th>
                    <th className="table-header px-3 py-1.5 text-right font-medium">wMAPE</th>
                    <th className="table-header px-3 py-1.5 text-right font-medium">sMAPE</th>
                    <th className="table-header px-3 py-1.5 text-right font-medium">RMSE</th>
                    <th
                      className="table-header px-3 py-1.5 text-right font-medium"
                      title="Against simply repeating last season. Below 1.00 is better than free."
                    >
                      vs naive
                    </th>
                    <th
                      className="table-header px-3 py-1.5 text-right font-medium"
                      title="What this model's uncertainty range costs: its width, plus a penalty for the actuals that fell outside it"
                    >
                      Range cost
                    </th>
                    <th className="table-header px-3 py-1.5 text-right font-medium">Score</th>
                    <th className="table-header px-3 py-1.5 text-right font-medium">Folds</th>
                    <th
                      className="table-header px-3 py-1.5 text-right font-medium"
                      title="Time spent backtesting this model, against the time it was allowed"
                    >
                      Fit time
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {data.candidates.map((candidate) => (
                    <CandidateRow
                      key={candidate.id}
                      candidate={candidate}
                      frequency={data.frequency}
                    />
                  ))}
                </tbody>
              </table>
            </div>
            <p className="mt-1.5 text-caption text-text-muted">
              Lower is better for every column. The winner is the lowest weighted score across
              backtest folds — accuracy first, with a model that quotes a range it cannot keep
              paying for it, and a simpler model preferred when two are close.
            </p>
          </section>
        </div>
      )}
    </Modal>
  );
}

function CandidateRow({
  candidate,
  frequency,
}: {
  candidate: ModelCandidate;
  frequency: ForecastFrequency;
}) {
  return (
    <tr
      className={cn(
        "border-b border-border last:border-0",
        candidate.selected && "bg-accent-soft/50",
      )}
    >
      <td className="px-3 py-2 text-meta text-text-primary">
        <span className="flex items-center gap-1.5">
          {candidate.selected ? (
            <Check className="h-3.5 w-3.5 shrink-0 text-accent" aria-label="selected" />
          ) : candidate.failed ? (
            <X className="h-3.5 w-3.5 shrink-0 text-negative" aria-label="failed" />
          ) : (
            <span className="w-3.5" aria-hidden />
          )}
          <span className={cn("truncate", candidate.selected && "font-semibold")}>
            {humanizeModel(candidate.model)}
          </span>
        </span>
        {candidate.failed && candidate.failure_reason ? (
          <span className="mt-0.5 block pl-5 text-caption text-text-muted">
            {candidate.failure_reason}
          </span>
        ) : (
          <>
            <TuningNote params={candidate.params} />
            <DriverNote params={candidate.params} frequency={frequency} />
          </>
        )}
      </td>
      <td className="px-3 py-2 text-right text-meta text-text-secondary num">
        {candidate.wmape === null ? "—" : `${candidate.wmape.toFixed(1)}%`}
      </td>
      <td className="px-3 py-2 text-right text-meta text-text-secondary num">
        {candidate.smape === null ? "—" : `${candidate.smape.toFixed(1)}%`}
      </td>
      <td className="px-3 py-2 text-right text-meta text-text-secondary num">
        {candidate.rmse === null ? "—" : formatCompact(candidate.rmse)}
      </td>
      <td
        className={cn(
          "px-3 py-2 text-right text-meta num",

          candidate.mase == null
            ? "text-text-muted"
            : candidate.mase < 1
              ? "text-positive"
              : "text-warning",
        )}
      >
        {candidate.mase == null ? "—" : candidate.mase.toFixed(2)}
      </td>
      <td className="px-3 py-2 text-right text-meta text-text-secondary num">
        {candidate.winkler == null ? "—" : formatCompact(candidate.winkler)}
      </td>
      <td className="px-3 py-2 text-right text-meta font-medium text-text-primary num">
        {formatScore(candidate.score)}
      </td>
      <td
        className={cn(
          "px-3 py-2 text-right text-meta num",
          candidate.folds_failed || candidate.folds_unconverged ? "text-warning" : "text-text-muted",
        )}
        title={describeFolds(candidate)}
      >
        {candidate.folds_planned > candidate.folds
          ? `${candidate.folds} of ${candidate.folds_planned}`
          : candidate.folds}
      </td>
      <td
        className={cn(
          "px-3 py-2 text-right text-meta num",
          candidate.stopped_by_budget
            ? "text-negative"
            : overran(candidate)
              ? "text-warning"
              : "text-text-muted",
        )}
        title={
          candidate.budget_seconds == null
            ? "A baseline: never stopped for time"
            : overran(candidate)
              ? `Allowed ${candidate.budget_seconds.toFixed(0)}s, checked before each fold; the last fold was already running and finished past it`
              : `Allowed ${candidate.budget_seconds.toFixed(0)}s, checked before each fold`
        }
      >
        {candidate.fit_seconds == null ? "—" : `${candidate.fit_seconds.toFixed(1)}s`}
      </td>
    </tr>
  );
}

function overran(candidate: ModelCandidate): boolean {
  return (
    candidate.budget_seconds != null &&
    candidate.fit_seconds != null &&
    candidate.fit_seconds > candidate.budget_seconds
  );
}

function describeFolds(candidate: ModelCandidate): string {
  const notes = [`${candidate.folds} of ${candidate.folds_planned} validation folds scored`];
  if (candidate.folds_failed) notes.push(`${candidate.folds_failed} failed to fit`);
  if (candidate.folds_unconverged) {
    notes.push(`${candidate.folds_unconverged} fitted without the optimiser converging`);
  }
  return notes.join("; ");
}

const USED_DRIVER = /^(?:driver_(.+)_lag_(\d+)|(.+) \(lag (\d+)\))$/;

function driverLabel(entry: string, frequency: ForecastFrequency): string {
  const match = USED_DRIVER.exec(entry);
  if (!match) return entry;
  const name = match[1] ?? match[3] ?? entry;
  const lag = Number(match[2] ?? match[4] ?? 0);
  return lag > 0 ? `${name} (${periodsAgo(lag, frequency)})` : name;
}

function DriverNote({
  params,
  frequency,
}: {
  params: Record<string, unknown>;
  frequency: ForecastFrequency;
}) {
  const offered = typeof params.drivers_offered === "number" ? params.drivers_offered : 0;
  if (offered <= 0 || !Array.isArray(params.drivers_used)) return null;

  const used = params.drivers_used
    .filter((entry): entry is string => typeof entry === "string")
    .map((entry) => driverLabel(entry, frequency));

  return (
    <span className="mt-0.5 block pl-5 text-caption text-text-muted">
      {`Used ${used.length} of ${offered} driver${offered === 1 ? "" : "s"} offered`}
      {used.length > 0 ? `: ${used.join(", ")}` : ""}.
    </span>
  );
}

function TuningNote({ params }: { params: Record<string, unknown> }) {
  const method = typeof params.tuning_method === "string" ? params.tuning_method : null;
  const evaluations =
    typeof params.tuning_evaluations === "number" ? params.tuning_evaluations : 0;
  const folds = typeof params.tuning_folds === "number" ? params.tuning_folds : 0;

  if (!method) return null;

  if (method.startsWith("defaults")) {
    return (
      <span className="mt-0.5 block pl-5 text-caption text-text-muted">
        {method.startsWith("defaults_all")
          ? `None of the ${evaluations} alternative settings tried could be fitted, so the standard ones were used.`
          : "Not enough history to try alternative settings, so the standard ones were used."}
      </span>
    );
  }

  const members = Array.isArray(params.members) ? (params.members as string[]) : null;
  const gain =
    typeof params.improvement_vs_best === "number" ? params.improvement_vs_best : null;

  return (
    <span className="mt-0.5 block pl-5 text-caption text-text-muted">
      Tried {evaluations} setting{evaluations === 1 ? "" : "s"}
      {folds > 0 ? ` over ${folds} fold${folds === 1 ? "" : "s"} of held-out history` : ""}
      {members ? `, combining ${members.map(humanizeModel).join(", ")}` : ""}.
      {gain !== null ? ` That was ${gain.toFixed(1)}% better than the best of them alone.` : ""}
    </span>
  );
}
