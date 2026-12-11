"use client";

import {
  AlertTriangle,
  BellOff,
  BellRing,
  CalendarClock,
  Check,
  Pause,
  Play,
  Trash2,
} from "lucide-react";

import { REPEAT_OPTIONS } from "@/components/dashboard/forecast-modal";
import { NO_REPEAT } from "@/components/dashboard/run-form";
import { Badge, Button, Card, EmptyState, ErrorState, Skeleton } from "@/components/ui/primitives";
import { Select } from "@/components/ui/select";
import {
  useAcknowledgeAlert,
  useAlerts,
  useDeleteForecastPlan,
  useForecastPlans,
  useRunForecastPlan,
  useUpdateForecastPlan,
} from "@/hooks/use-dashboard";
import { formatPercent, formatRelativeTime, formatTimeUntil } from "@/lib/format";
import { cn } from "@/lib/utils";
import { confirm } from "@/stores/confirm-store";
import type { Alert, AlertKind, ForecastPlan, ForecastRun, PlanTrigger, RunStatus } from "@/types/api";

const ALERT_KINDS: Record<AlertKind, string> = {
  run_failed: "Failed run",
  stale_input: "Stale input",
  drift: "Drift",
};

const TRIGGERS: Record<PlanTrigger, string> = {
  manual: "by hand",
  schedule: "on schedule",
  new_data: "on new data",
};

const RUN_TONES: Record<RunStatus, "positive" | "negative" | "accent"> = {
  completed: "positive",
  failed: "negative",
  pending: "accent",
  running: "accent",
};

function scheduleValue(minutes: number | null): string {
  if (minutes === null) return NO_REPEAT;
  const known = REPEAT_OPTIONS.some((option) => option.value === String(minutes));
  return known ? String(minutes) : NO_REPEAT;
}

export function AlertsPanel() {
  const { data, isPending, isError, error, refetch } = useAlerts();
  const acknowledge = useAcknowledgeAlert();

  return (
    <Card className="overflow-hidden">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border px-4 py-3.5">
        <div>
          <h2 className="panel-title">Alerts</h2>
          <p className="mt-0.5 text-caption text-text-muted">
            One alert per failing plan, run, sync or drifting forecast. It counts repeats and
            closes itself when the cause clears.
          </p>
        </div>
      </div>
      {isPending ? (
        <Skeleton className="m-4 h-16" />
      ) : isError ? (
        <ErrorState error={error} onRetry={() => void refetch()} />
      ) : data.length === 0 ? (
        <EmptyState icon={BellOff} title="No open alerts" message="Failed runs, stale inputs and sustained drift show up here." />
      ) : (
        data.map((alert) => (
          <AlertRow
            key={alert.id}
            alert={alert}
            busy={acknowledge.isPending && acknowledge.variables === alert.id}
            onAcknowledge={() => acknowledge.mutate(alert.id)}
          />
        ))
      )}
    </Card>
  );
}

function AlertRow({
  alert,
  busy,
  onAcknowledge,
}: {
  alert: Alert;
  busy: boolean;
  onAcknowledge: () => void;
}) {
  const critical = alert.severity === "critical";
  const quiet = alert.acknowledged_at !== null;
  return (
    <div className={cn("flex flex-col gap-3 border-b border-border px-4 py-3 last:border-0 sm:flex-row sm:items-center", quiet && "opacity-70")}>
      <div className="flex min-w-0 flex-1 items-start gap-3">
        <span
          className={cn(
            "mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-input",
            critical ? "bg-negative-soft text-negative" : "bg-warning-soft text-warning",
          )}
        >
          {critical ? <BellRing className="h-4 w-4" aria-hidden /> : <AlertTriangle className="h-4 w-4" aria-hidden />}
        </span>
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-meta font-semibold text-text-primary">{alert.title}</p>
            <Badge tone={critical ? "negative" : "warning"}>{ALERT_KINDS[alert.kind]}</Badge>
            {alert.occurrences > 1 ? <Badge>×{alert.occurrences}</Badge> : null}
          </div>
          <p className="mt-0.5 text-caption text-text-muted">{alert.message}</p>
          <p className="mt-0.5 text-caption text-text-muted" title={alert.last_seen_at}>
            Since {formatRelativeTime(alert.first_seen_at)}
            {alert.occurrences > 1 ? ` · last ${formatRelativeTime(alert.last_seen_at)}` : ""}
          </p>
        </div>
      </div>
      {quiet ? (
        <span className="flex items-center gap-1 text-caption text-text-muted">
          <Check className="h-3.5 w-3.5" aria-hidden />
          Acknowledged
        </span>
      ) : (
        <Button size="sm" variant="ghost" icon={Check} loading={busy} onClick={onAcknowledge}>
          Acknowledge
        </Button>
      )}
    </div>
  );
}

export function PlansPanel() {
  const { data, isPending, isError, error, refetch } = useForecastPlans();

  return (
    <Card className="overflow-hidden">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border px-4 py-3.5">
        <div>
          <h2 className="panel-title">Forecast plans</h2>
          <p className="mt-0.5 text-caption text-text-muted">
            Saved forecasts that run again on a schedule or when their data changes. Each run is
            scored once actuals cover its periods.
          </p>
        </div>
      </div>
      {isPending ? (
        <Skeleton className="m-4 h-24" />
      ) : isError ? (
        <ErrorState error={error} onRetry={() => void refetch()} />
      ) : data.length === 0 ? (
        <EmptyState
          icon={CalendarClock}
          title="No forecast plans yet"
          message="Choose a schedule under Repeat when you run a forecast to keep it up to date on its own."
        />
      ) : (
        data.map((plan) => <PlanRow key={plan.id} plan={plan} />)
      )}
    </Card>
  );
}

function PlanRow({ plan }: { plan: ForecastPlan }) {
  const run = useRunForecastPlan();
  const update = useUpdateForecastPlan();
  const remove = useDeleteForecastPlan();
  const latest: ForecastRun | undefined = plan.runs[0];
  const active = latest?.status === "pending" || latest?.status === "running";
  const target = typeof plan.settings.target_column === "string" ? plan.settings.target_column : "the dataset's target";

  async function deletePlan() {
    const confirmed = await confirm({
      title: "Delete this plan?",
      message: `"${plan.name}" stops repeating. The forecasts it already made are kept.`,
      confirmLabel: "Delete plan",
      tone: "danger",
    });
    if (confirmed) remove.mutate(plan.id);
  }

  return (
    <div className="border-b border-border px-4 py-3.5 last:border-0">
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <p className="truncate text-meta font-semibold text-text-primary">{plan.name}</p>
            {plan.enabled ? null : <Badge>Paused</Badge>}
          </div>
          <p className="mt-0.5 text-caption text-text-muted">Forecasts {target}</p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <Button size="sm" icon={Play} loading={run.isPending} disabled={active} onClick={() => run.mutate(plan.id)} title={active ? "A forecast from this plan is still running" : undefined}>
            Run now
          </Button>
          <Button size="sm" variant="ghost" icon={plan.enabled ? Pause : Play} disabled={update.isPending} onClick={() => update.mutate({ id: plan.id, enabled: !plan.enabled })}>
            {plan.enabled ? "Pause" : "Resume"}
          </Button>
          <Button size="sm" variant="ghost" icon={Trash2} loading={remove.isPending} onClick={() => void deletePlan()} aria-label={`Delete ${plan.name}`} />
        </div>
      </div>

      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 text-caption sm:grid-cols-4">
        <div>
          <dt className="text-text-muted">Schedule</dt>
          <dd className="mt-0.5">
            <Select
              label="Schedule"
              value={scheduleValue(plan.interval_minutes)}
              disabled={update.isPending}
              onChange={(value) => update.mutate({ id: plan.id, interval_minutes: value === NO_REPEAT ? null : Number(value) })}
              options={REPEAT_OPTIONS}
            />
          </dd>
        </div>
        <div>
          <dt className="text-text-muted">On new data</dt>
          <dd className="mt-1.5">
            <label className="flex cursor-pointer items-center gap-2 font-medium text-text-primary">
              <input
                type="checkbox"
                checked={plan.on_new_data}
                disabled={update.isPending}
                onChange={(event) => update.mutate({ id: plan.id, on_new_data: event.target.checked })}
                className="h-3.5 w-3.5 accent-[var(--accent)]"
              />
              {plan.on_new_data ? "Runs again" : "Ignored"}
            </label>
          </dd>
        </div>
        <div>
          <dt className="text-text-muted">Next run</dt>
          <dd className="mt-0.5 font-medium text-text-primary" title={plan.next_run_at ?? undefined}>
            {!plan.enabled ? "Paused" : plan.interval_minutes === null ? (plan.on_new_data ? "When data changes" : "By hand") : formatTimeUntil(plan.next_run_at)}
          </dd>
        </div>
        <div>
          <dt className="text-text-muted">Last accuracy</dt>
          <dd className="mt-0.5 font-medium text-text-primary num">
            {formatPercent(plan.runs.find((item) => item.realized_accuracy !== null)?.realized_accuracy ?? null)}
          </dd>
        </div>
      </dl>

      {plan.last_error ? (
        <p className="mt-3 rounded-card border border-negative-border bg-negative-soft px-3 py-2 text-caption text-negative">
          The last scheduled forecast could not start: {plan.last_error}
        </p>
      ) : null}

      {plan.runs.length > 0 ? (
        <ul className="mt-3 flex flex-wrap gap-1.5" aria-label={`Recent forecasts of ${plan.name}`}>
          {plan.runs.map((item) => (
            <li key={item.id} title={item.error_message ?? item.name}>
              <Badge tone={RUN_TONES[item.status]}>
                {item.status} {item.plan_trigger ? TRIGGERS[item.plan_trigger] : ""} · {formatRelativeTime(item.created_at)}
              </Badge>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
