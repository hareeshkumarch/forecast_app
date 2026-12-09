"use client";

import { AlertTriangle, CheckCheck, History, RefreshCw, RotateCcw, Trash2 } from "lucide-react";
import { useState } from "react";

import { Modal } from "@/components/ui/modal";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorState,
  Field,
  Input,
  Skeleton,
} from "@/components/ui/primitives";
import { Select } from "@/components/ui/select";
import {
  useConnectorSyncs,
  useRunConnectorSync,
  useStopConnectorSync,
  useSyncAttempts,
  useUpdateConnectorSync,
} from "@/hooks/use-dashboard";
import { formatInteger, formatRelativeTime, formatTimeUntil } from "@/lib/format";
import { confirm } from "@/stores/confirm-store";
import type { ConnectorSync, SyncAttempt, SyncMode, SyncOutcome, SyncState } from "@/types/api";

export const REFRESH_OPTIONS = [
  { value: "15", label: "Every 15 minutes" },
  { value: "60", label: "Hourly" },
  { value: "360", label: "Every 6 hours" },
  { value: "1440", label: "Daily" },
  { value: "10080", label: "Weekly" },
  { value: "manual", label: "Only when I press Sync now" },
];

const STATES: Record<SyncState, { label: string; tone: "positive" | "negative" | "warning" }> = {
  healthy: { label: "Healthy", tone: "positive" },
  failing: { label: "Failing", tone: "negative" },
  needs_review: { label: "Needs review", tone: "warning" },
};

const OUTCOMES: Record<SyncOutcome, { label: string; tone: "positive" | "neutral" | "warning" | "negative" }> = {
  published: { label: "New version", tone: "positive" },
  unchanged: { label: "Up to date", tone: "neutral" },
  needs_review: { label: "Needs review", tone: "warning" },
  failed: { label: "Failed", tone: "negative" },
};

const MODES: Record<SyncMode, string> = {
  initial: "First import",
  scheduled: "Scheduled",
  manual: "Sync now",
  backfill: "Backfill",
};

function refreshValue(minutes: number | null): string {
  return minutes === null ? "manual" : String(minutes);
}

function sourceLabel(sync: ConnectorSync): string {
  if (sync.query) return " · custom query";
  if (!sync.table_name) return "";
  return ` · ${sync.schema_name ? `${sync.schema_name}.${sync.table_name}` : sync.table_name}`;
}

export function ConnectorSyncs() {
  const { data, isPending, isError, error, refetch } = useConnectorSyncs();
  const [backfilling, setBackfilling] = useState<ConnectorSync | null>(null);
  const [tracing, setTracing] = useState<ConnectorSync | null>(null);

  return (
    <section aria-label="Scheduled syncs" className="mt-6">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-subhead font-semibold text-text-primary">Scheduled syncs</h2>
        <p className="text-caption text-text-muted">
          Datasets that refresh from their source. A change publishes a new version only after it
          passes the same checks as an upload.
        </p>
      </div>

      {isPending ? (
        <div className="mt-3 space-y-3" aria-hidden>
          <Skeleton className="h-36 w-full" />
          <Skeleton className="h-36 w-full" />
        </div>
      ) : isError ? (
        <Card className="mt-3">
          <ErrorState error={error} onRetry={() => void refetch()} />
        </Card>
      ) : data.length === 0 ? (
        <Card className="mt-3">
          <EmptyState
            icon={RefreshCw}
            title="Nothing is kept in sync yet"
            message="Tick Keep in sync when you import from a connector, and the dataset refreshes on the schedule you choose."
          />
        </Card>
      ) : (
        <div className="mt-3 space-y-3">
          {data.map((sync) => (
            <SyncCard
              key={sync.id}
              sync={sync}
              onBackfill={() => setBackfilling(sync)}
              onHistory={() => setTracing(sync)}
            />
          ))}
        </div>
      )}

      <BackfillModal sync={backfilling} onClose={() => setBackfilling(null)} />
      <HistoryModal sync={tracing} onClose={() => setTracing(null)} />
    </section>
  );
}

function SyncCard({
  sync,
  onBackfill,
  onHistory,
}: {
  sync: ConnectorSync;
  onBackfill: () => void;
  onHistory: () => void;
}) {
  const run = useRunConnectorSync();
  const update = useUpdateConnectorSync();
  const stop = useStopConnectorSync();
  const state = STATES[sync.state];
  const busy = sync.running || run.isPending;

  async function publishSchema() {
    const confirmed = await confirm({
      title: "Publish the new schema?",
      message:
        "The whole source is fetched again and published as a new version. Columns the dataset " +
        "relied on that are gone are mapped afresh, so check the dataset's mapping before the " +
        "next forecast.",
      confirmLabel: "Publish new schema",
    });
    if (confirmed) run.mutate({ id: sync.id, accept_schema: true });
  }

  async function stopSyncing() {
    const confirmed = await confirm({
      title: "Stop syncing this dataset?",
      message:
        `"${sync.dataset_name}" stops refreshing from ${sync.connector_name}. The dataset, ` +
        "its versions and every forecast built on them are kept.",
      confirmLabel: "Stop syncing",
    });
    if (confirmed) stop.mutate(sync.id);
  }

  return (
    <Card className="flex flex-col p-4">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <h3 className="truncate text-subhead font-semibold text-text-primary">{sync.dataset_name}</h3>
          <p className="mt-0.5 truncate text-caption text-text-muted">
            {sync.connector_name}
            {sourceLabel(sync)}
          </p>
        </div>
        {busy ? (
          <Badge tone="accent">Syncing…</Badge>
        ) : (
          <Badge tone={state.tone}>
            {state.label}
            {sync.state === "failing" ? ` ×${sync.consecutive_failures}` : ""}
          </Badge>
        )}
      </div>

      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 text-caption sm:grid-cols-4">
        <div>
          <dt className="text-text-muted">Refresh</dt>
          <dd className="mt-0.5">
            <Select
              label="Refresh"
              value={refreshValue(sync.interval_minutes)}
              disabled={update.isPending}
              onChange={(value) =>
                update.mutate({
                  id: sync.id,
                  interval_minutes: value === "manual" ? null : Number(value),
                })
              }
              options={REFRESH_OPTIONS}
            />
          </dd>
        </div>
        <div>
          <dt className="text-text-muted">Last success</dt>
          <dd className="mt-0.5 font-medium text-text-primary" title={sync.last_success_at ?? undefined}>
            {sync.last_success_at ? formatRelativeTime(sync.last_success_at) : "Never"}
          </dd>
        </div>
        <div>
          <dt className="text-text-muted">Next run</dt>
          <dd className="mt-0.5 font-medium text-text-primary" title={sync.next_run_at ?? undefined}>
            {sync.state === "needs_review"
              ? "Waiting on review"
              : sync.interval_minutes === null
                ? "Manual"
                : formatTimeUntil(sync.next_run_at)}
          </dd>
        </div>
        <div>
          <dt className="text-text-muted">New rows</dt>
          <dd className="mt-0.5 truncate font-medium text-text-primary" title={sync.cursor_value ?? undefined}>
            {sync.cursor_column
              ? `${sync.cursor_column} > ${sync.cursor_value ?? "start"}`
              : "Full reload"}
          </dd>
        </div>
      </dl>

      {sync.state === "needs_review" && sync.review_reason ? (
        <div className="mt-3 flex items-start gap-2 rounded-card border border-warning-border bg-warning-soft px-3 py-2">
          <AlertTriangle className="mt-px h-3.5 w-3.5 shrink-0 text-warning" aria-hidden />
          <div className="text-caption">
            <p className="text-warning">{sync.review_reason}</p>
            <p className="mt-1 text-text-muted">
              Nothing was published. Fix the source and press Sync now, or publish the new
              schema and check the dataset&apos;s mapping.
            </p>
          </div>
        </div>
      ) : sync.state === "failing" && sync.last_error ? (
        <p className="mt-3 rounded-card border border-negative-border bg-negative-soft px-3 py-2 text-caption text-negative">
          {sync.last_error}
          {sync.interval_minutes !== null ? ` Retrying ${formatTimeUntil(sync.next_run_at)}.` : ""}
        </p>
      ) : null}

      <div className="mt-auto flex flex-wrap items-center gap-1.5 pt-3">
        <Button
          size="sm"
          icon={RefreshCw}
          loading={run.isPending}
          disabled={busy}
          onClick={() => run.mutate({ id: sync.id })}
        >
          Sync now
        </Button>
        {sync.state === "needs_review" ? (
          <Button size="sm" variant="ghost" icon={CheckCheck} disabled={busy} onClick={() => void publishSchema()}>
            Publish new schema
          </Button>
        ) : null}
        <Button size="sm" variant="ghost" icon={RotateCcw} disabled={busy} onClick={onBackfill}>
          Backfill
        </Button>
        <Button size="sm" variant="ghost" icon={History} onClick={onHistory}>
          History
        </Button>
        <Button
          size="sm"
          variant="ghost"
          icon={Trash2}
          loading={stop.isPending}
          onClick={() => void stopSyncing()}
          className="ml-auto text-negative hover:bg-negative-soft"
        >
          Stop syncing
        </Button>
      </div>
    </Card>
  );
}

function BackfillModal({ sync, onClose }: { sync: ConnectorSync | null; onClose: () => void }) {
  const run = useRunConnectorSync();
  const [since, setSince] = useState("");
  const [whole, setWhole] = useState(false);
  const everything = whole || !sync?.cursor_column;

  function close() {
    setSince("");
    setWhole(false);
    run.reset();
    onClose();
  }

  function submit() {
    if (!sync) return;
    run.mutate(
      everything ? { id: sync.id, full: true } : { id: sync.id, since: since.trim() },
      { onSuccess: close },
    );
  }

  return (
    <Modal
      open={sync !== null}
      onClose={close}
      title={sync ? `Backfill ${sync.dataset_name}` : "Backfill"}
      description="Fetches rows again and replaces what the dataset holds for them, so corrections made at the source come through. The result is a new version; older versions stay as they were."
      busy={run.isPending}
      footer={
        <>
          <Button variant="ghost" onClick={close}>
            Cancel
          </Button>
          <Button
            variant="primary"
            onClick={submit}
            loading={run.isPending}
            disabled={!everything && !since.trim()}
          >
            Backfill
          </Button>
        </>
      }
    >
      {sync?.cursor_column ? (
        <div className="space-y-3">
          <label className="flex items-center gap-2">
            <input
              type="radio"
              checked={!whole}
              onChange={() => setWhole(false)}
              className="h-3.5 w-3.5 accent-[color:var(--accent)]"
            />
            <span className="text-meta text-text-primary">Rows after a point</span>
          </label>
          <Field
            label={`Reload rows where ${sync.cursor_column} is after`}
            hint={sync.cursor_value ? `The sync has reached ${sync.cursor_value}.` : undefined}
          >
            <Input
              value={since}
              disabled={whole}
              onChange={(event) => setSince(event.target.value)}
              placeholder={sync.cursor_value ?? "2024-01-01"}
            />
          </Field>
          <label className="flex items-center gap-2">
            <input
              type="radio"
              checked={whole}
              onChange={() => setWhole(true)}
              className="h-3.5 w-3.5 accent-[color:var(--accent)]"
            />
            <span className="text-meta text-text-primary">The whole source</span>
          </label>
        </div>
      ) : (
        <p className="text-caption text-text-secondary">
          This sync has no column marking new rows, so the whole source is fetched again.
        </p>
      )}
    </Modal>
  );
}

function HistoryModal({ sync, onClose }: { sync: ConnectorSync | null; onClose: () => void }) {
  const attempts = useSyncAttempts(sync?.id ?? null);

  return (
    <Modal
      open={sync !== null}
      onClose={onClose}
      title={sync ? `Sync history of ${sync.dataset_name}` : "Sync history"}
      description="Every attempt, kept whether it published, found nothing new, stopped for review or failed."
      size="lg"
    >
      {attempts.isPending ? (
        <div className="space-y-2" aria-hidden>
          <Skeleton className="h-12 w-full" />
          <Skeleton className="h-12 w-full" />
        </div>
      ) : attempts.isError ? (
        <ErrorState error={attempts.error} onRetry={() => void attempts.refetch()} />
      ) : (
        <ol className="divide-y divide-border">
          {attempts.data.map((attempt) => (
            <AttemptRow key={attempt.id} attempt={attempt} />
          ))}
        </ol>
      )}
    </Modal>
  );
}

function AttemptRow({ attempt }: { attempt: SyncAttempt }) {
  const outcome = OUTCOMES[attempt.outcome];
  return (
    <li className="py-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={outcome.tone}>{outcome.label}</Badge>
        <span className="text-meta text-text-primary">{MODES[attempt.mode]}</span>
        <span className="text-caption text-text-muted" title={attempt.started_at}>
          {formatRelativeTime(attempt.started_at)}
        </span>
        <span className="ml-auto text-caption text-text-secondary num">
          {formatInteger(attempt.rows_fetched)} fetched
          {attempt.rows_total !== null ? ` · ${formatInteger(attempt.rows_total)} in the dataset` : ""}
        </span>
      </div>
      {attempt.cursor_from || attempt.cursor_to ? (
        <p className="mt-1 text-caption text-text-muted">
          {attempt.cursor_from ? `After ${attempt.cursor_from}` : "From the start"}
          {attempt.cursor_to ? ` · up to ${attempt.cursor_to}` : ""}
        </p>
      ) : null}
      {attempt.message ? (
        <p className="mt-1 text-caption text-text-secondary">{attempt.message}</p>
      ) : null}
    </li>
  );
}
