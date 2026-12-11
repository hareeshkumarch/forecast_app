"use client";

import { Pause, Play, Radar, ScrollText, Search, ShieldOff, Users, X } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorState,
  Input,
  PanelHeader,
  Skeleton,
} from "@/components/ui/primitives";
import { RefreshButton } from "@/components/ui/refresh-button";
import { Select } from "@/components/ui/select";
import { useActivity, useCurrentUser, useServerLogs } from "@/hooks/use-dashboard";
import { useDebounced } from "@/hooks/use-debounced";
import { humanizeKey } from "@/lib/format";
import { cn } from "@/lib/utils";
import type {
  ActivityRead,
  LogLevel,
  PersonActivity,
  RunActivity,
  ServerLogEntry,
  SyncActivity,
} from "@/types/api";

const LEVELS: { value: LogLevel; label: string }[] = [
  { value: "DEBUG", label: "All levels" },
  { value: "INFO", label: "Info and above" },
  { value: "WARNING", label: "Warnings and errors" },
  { value: "ERROR", label: "Errors only" },
];

const LEVEL_TONE: Record<string, "neutral" | "warning" | "negative"> = {
  WARNING: "warning",
  ERROR: "negative",
  CRITICAL: "negative",
};

const ROLE_LABEL: Record<PersonActivity["role"], string> = {
  admin: "Administrator",
  member: "Member",
  viewer: "Read-only",
};

function elapsed(from: string | null, to: string): string {
  if (!from) return "—";
  const seconds = Math.max(0, Math.round((Date.parse(to) - Date.parse(from)) / 1000));
  if (Number.isNaN(seconds)) return "—";
  if (seconds < 60) return `${seconds}s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
  if (seconds < 86_400) return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`;
  return `${Math.floor(seconds / 86_400)}d`;
}

function ago(from: string | null, to: string): string {
  const span = elapsed(from, to);
  return span === "—" ? span : `${span} ago`;
}

function starter(run: RunActivity): string {
  if (run.started_by) return run.started_by;
  return run.trigger && run.trigger !== "manual" ? humanizeKey(run.trigger) : "—";
}

export function ActivityWorkspace() {
  const { data: me, isPending } = useCurrentUser();
  const administers = Boolean(me?.is_admin || me?.authenticated === false);

  return (
    <main
      id="main-content"
      className="scroll-thin min-w-0 flex-1 overflow-y-auto bg-canvas px-4 py-4 sm:px-6 sm:py-5"
    >
      {isPending ? (
        <div className="space-y-3" aria-hidden>
          <Skeleton className="h-10 w-64" />
          <Skeleton className="h-64 w-full" />
        </div>
      ) : administers ? (
        <Watch />
      ) : (
        <Card>
          <EmptyState
            icon={ShieldOff}
            title="Administrators only"
            message="This page shows every workspace and the server log, so only administrators can open it."
          />
        </Card>
      )}
    </main>
  );
}

function Watch() {
  const { data, isPending, isError, error, refetch, isFetching, dataUpdatedAt } = useActivity();

  return (
    <>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-heading font-semibold tracking-[-0.015em] text-text-primary">
            Activity
          </h1>
          <p className="mt-0.5 text-meta text-text-secondary">
            What is running in every workspace, who is signed in, and what the server is logging.
            Who changed which data is under{" "}
            <Link href="/account" className="font-medium text-text-primary underline underline-offset-2 hover:text-accent">
              Account
            </Link>
            .
          </p>
        </div>
        <RefreshButton
          updatedAt={dataUpdatedAt}
          isFetching={isFetching}
          onRefresh={() => void refetch()}
        />
      </div>

      {isPending ? (
        <div className="mt-4 space-y-3" aria-hidden>
          <Skeleton className="h-48 w-full" />
          <div className="grid gap-3 xl:grid-cols-2">
            <Skeleton className="h-64" />
            <Skeleton className="h-64" />
          </div>
        </div>
      ) : isError ? (
        <Card className="mt-4">
          <ErrorState error={error} onRetry={() => void refetch()} />
        </Card>
      ) : (
        <>
          <RunningNow activity={data} />
          <div className="mt-3 grid gap-3 xl:grid-cols-[0.8fr_1.2fr]">
            <People people={data.people} now={data.at} />
            <RecentRuns runs={data.recent} now={data.at} />
          </div>
        </>
      )}

      <ServerLog />
    </>
  );
}

function RunningNow({ activity }: { activity: ActivityRead }) {
  const { running, syncs, at } = activity;
  const busy = running.filter((run) => run.status === "running").length;
  const queued = running.length - busy;
  const stalled = running.filter((run) => run.stalled).length;
  const counts = [
    `${busy} running`,
    `${queued} queued`,
    stalled ? `${stalled} not reporting` : null,
    syncs.length ? `${syncs.length} syncing` : null,
  ].filter(Boolean);

  return (
    <Card className="mt-4 overflow-hidden">
      <PanelHeader
        title="Running now"
        subtitle={`${counts.join(" · ")}. Updates every 5 seconds.`}
      />
      {running.length === 0 && syncs.length === 0 ? (
        <EmptyState
          icon={Radar}
          title="Nothing is running"
          message="Forecasts and connector syncs show up here while they run."
          className="border-t border-border"
        />
      ) : (
        <div className="scroll-thin overflow-x-auto border-t border-border">
          <table className="w-full min-w-[720px] border-collapse">
            <thead>
              <tr className="border-b border-border bg-surface-muted">
                <th className="table-header px-3 py-2 text-left">What</th>
                <th className="table-header px-3 py-2 text-left">Started by</th>
                <th className="table-header px-3 py-2 text-left">Stage</th>
                <th className="table-header px-3 py-2 text-right">For</th>
                <th className="table-header px-3 py-2 text-right">State</th>
              </tr>
            </thead>
            <tbody>
              {running.map((run) => (
                <RunRow key={run.id} run={run} now={at} />
              ))}
              {syncs.map((sync) => (
                <SyncRow key={sync.id} sync={sync} now={at} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function RunRow({ run, now }: { run: RunActivity; now: string }) {
  const percent = Math.round(Math.min(Math.max(run.progress, 0), 1) * 100);
  const state = run.stalled ? "Not reporting" : run.status === "running" ? "Running" : "Queued";
  const tone = run.stalled ? "warning" : run.status === "running" ? "accent" : "neutral";

  return (
    <tr className="border-b border-border align-top last:border-0">
      <td className="px-3 py-2.5">
        <span className="block max-w-[260px] truncate text-meta font-medium text-text-primary">
          {run.name}
        </span>
        <span className="block max-w-[260px] truncate text-caption text-text-muted">
          {run.dataset} · {run.workspace}
        </span>
      </td>
      <td className="max-w-[200px] truncate px-3 py-2.5 text-meta text-text-secondary">
        {starter(run)}
      </td>
      <td className="px-3 py-2.5">
        <span className="block text-meta text-text-secondary">
          {humanizeKey(run.stage)}
          {run.attempt > 1 ? <span className="text-text-muted"> · attempt {run.attempt}</span> : null}
        </span>
        {run.status === "running" ? (
          <div
            className="mt-1.5 h-1 w-32 overflow-hidden bg-surface-muted"
            role="progressbar"
            aria-label={`${run.name} progress`}
            aria-valuenow={percent}
            aria-valuemin={0}
            aria-valuemax={100}
          >
            <div className="h-full bg-accent" style={{ width: `${Math.max(percent, 3)}%` }} />
          </div>
        ) : null}
      </td>
      <td className="whitespace-nowrap px-3 py-2.5 text-right text-meta text-text-secondary num">
        {elapsed(run.started_at ?? run.created_at, now)}
      </td>
      <td className="px-3 py-2.5 text-right">
        <Badge tone={tone}>{state}</Badge>
        {run.stalled ? (
          <span className="mt-1 block text-caption text-text-muted">
            Last heard {ago(run.heartbeat_at ?? run.started_at, now)}
          </span>
        ) : null}
      </td>
    </tr>
  );
}

function SyncRow({ sync, now }: { sync: SyncActivity; now: string }) {
  return (
    <tr className="border-b border-border align-top last:border-0">
      <td className="px-3 py-2.5">
        <span className="block max-w-[260px] truncate text-meta font-medium text-text-primary">
          Sync from {sync.connector}
        </span>
        <span className="block max-w-[260px] truncate text-caption text-text-muted">
          {sync.dataset} · {sync.workspace}
        </span>
      </td>
      <td className="max-w-[200px] truncate px-3 py-2.5 text-meta text-text-secondary">
        {sync.started_by ?? "—"}
      </td>
      <td className="px-3 py-2.5 text-meta text-text-secondary">
        {sync.consecutive_failures
          ? `${sync.consecutive_failures} failed in a row before this`
          : `Last success ${ago(sync.last_success_at, now)}`}
      </td>
      <td className="whitespace-nowrap px-3 py-2.5 text-right text-meta text-text-secondary num">
        {elapsed(sync.running_since, now)}
      </td>
      <td className="px-3 py-2.5 text-right">
        <Badge tone="accent">Syncing</Badge>
      </td>
    </tr>
  );
}

function People({ people, now }: { people: PersonActivity[]; now: string }) {
  const online = people.filter((person) => person.online).length;

  return (
    <Card className="overflow-hidden">
      <PanelHeader
        title="People"
        subtitle={`${online} signed in now. Seen means the app was open in their browser.`}
      />
      {people.length === 0 ? (
        <EmptyState
          icon={Users}
          title="No one has signed in yet"
          message="With sign-in switched off, people are not tracked."
          className="border-t border-border"
        />
      ) : (
        <ul className="scroll-thin max-h-[420px] divide-y divide-border overflow-y-auto border-t border-border">
          {people.map((person) => (
            <li key={person.id} className="flex items-center gap-3 px-4 py-2.5">
              <span
                className={cn(
                  "size-2 shrink-0 rounded-full",
                  person.online ? "bg-positive" : "bg-border-strong",
                )}
                aria-hidden
              />
              <div className="min-w-0 flex-1">
                <p className="truncate text-meta font-medium text-text-primary">
                  {person.name || person.email}
                </p>
                <p className="truncate text-caption text-text-muted">
                  {person.name ? `${person.email} · ` : ""}
                  {ROLE_LABEL[person.role]}
                  {person.status === "approved" ? "" : ` · ${humanizeKey(person.status)}`}
                </p>
              </div>
              <span className="shrink-0 text-caption text-text-muted">
                {person.online ? "Online" : ago(person.last_seen_at, now)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function RecentRuns({ runs, now }: { runs: RunActivity[]; now: string }) {
  return (
    <Card className="overflow-hidden">
      <PanelHeader title="Recent runs" subtitle="The latest finished forecasts, in every workspace." />
      {runs.length === 0 ? (
        <EmptyState
          icon={Radar}
          title="No finished runs yet"
          className="border-t border-border"
        />
      ) : (
        <div className="scroll-thin max-h-[420px] overflow-auto border-t border-border">
          <table className="w-full min-w-[560px] border-collapse">
            <thead className="sticky top-0 bg-surface-muted">
              <tr className="border-b border-border">
                <th className="table-header px-3 py-2 text-left">Run</th>
                <th className="table-header px-3 py-2 text-left">Started by</th>
                <th className="table-header px-3 py-2 text-left">Outcome</th>
                <th className="table-header px-3 py-2 text-right">Finished</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((run) => (
                <tr key={run.id} className="border-b border-border align-top last:border-0">
                  <td className="px-3 py-2.5">
                    <span className="block max-w-[220px] truncate text-meta font-medium text-text-primary">
                      {run.name}
                    </span>
                    <span className="block max-w-[220px] truncate text-caption text-text-muted">
                      {run.dataset} · {run.workspace}
                    </span>
                  </td>
                  <td className="max-w-[180px] truncate px-3 py-2.5 text-meta text-text-secondary">
                    {starter(run)}
                  </td>
                  <td className="px-3 py-2.5">
                    <Badge tone={run.status === "completed" ? "positive" : "negative"}>
                      {run.status === "completed" ? "Completed" : "Failed"}
                    </Badge>
                    {run.error_message ? (
                      <span
                        className="mt-1 block max-w-[260px] truncate text-caption text-text-muted"
                        title={run.error_message}
                      >
                        {run.error_message}
                      </span>
                    ) : null}
                  </td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-right text-caption text-text-muted">
                    {ago(run.completed_at ?? run.created_at, now)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function ServerLog() {
  const [level, setLevel] = useState<LogLevel>("DEBUG");
  const [search, setSearch] = useState("");
  const [live, setLive] = useState(true);
  const settled = useDebounced(search.trim(), 250);
  const { data, isPending, isError, error, refetch } = useServerLogs(
    { level, search: settled || undefined, limit: 300 },
    live,
  );
  const entries = data?.entries ?? [];

  return (
    <Card className="mt-3 overflow-hidden">
      <PanelHeader
        title="Server log"
        subtitle={`Newest first. This server keeps its last ${
          data?.capacity.toLocaleString() ?? "few thousand"
        } lines in memory; background worker processes log to their own output.`}
        actions={
          <Button
            size="sm"
            variant={live ? "secondary" : "primary"}
            icon={live ? Pause : Play}
            onClick={() => setLive((value) => !value)}
          >
            {live ? "Pause" : "Resume"}
          </Button>
        }
      />

      <div className="flex flex-wrap items-center gap-2 border-t border-border px-4 py-3">
        <Select
          value={level}
          onChange={(next) => setLevel(next as LogLevel)}
          options={LEVELS}
          label="Log level"
          className="w-[184px]"
        />
        <div className="relative min-w-0 flex-1 sm:max-w-sm">
          <Search
            className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-text-muted"
            aria-hidden
          />
          <Input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Search messages or a request id"
            aria-label="Search the server log"
            className="pl-8 pr-8"
          />
          {search ? (
            <button
              type="button"
              onClick={() => setSearch("")}
              aria-label="Clear search"
              className="absolute right-1.5 top-1/2 flex size-6 -translate-y-1/2 items-center justify-center text-text-muted hover:text-text-primary"
            >
              <X className="size-3.5" aria-hidden />
            </button>
          ) : null}
        </div>
        {live ? (
          <span className="flex items-center gap-1.5 text-caption text-text-muted">
            <span className="size-1.5 animate-pulse rounded-full bg-positive" aria-hidden />
            Live
          </span>
        ) : (
          <span className="text-caption text-text-muted">Paused</span>
        )}
      </div>

      {isPending ? (
        <div className="space-y-1.5 px-4 pb-4" aria-hidden>
          {Array.from({ length: 6 }).map((_, index) => (
            <Skeleton key={index} className="h-6 w-full" />
          ))}
        </div>
      ) : isError ? (
        <ErrorState error={error} onRetry={() => void refetch()} />
      ) : entries.length === 0 ? (
        <EmptyState
          icon={ScrollText}
          title="No log lines match"
          message={settled ? "Try a shorter search or a lower level." : "Nothing has been logged yet."}
          className="border-t border-border"
        />
      ) : (
        <ol className="scroll-thin max-h-[520px] overflow-y-auto border-t border-border font-mono text-caption">
          {entries.map((entry) => (
            <LogLine key={entry.id} entry={entry} onRequest={setSearch} />
          ))}
        </ol>
      )}
    </Card>
  );
}

function LogLine({
  entry,
  onRequest,
}: {
  entry: ServerLogEntry;
  onRequest: (requestId: string) => void;
}) {
  const time = new Date(entry.at).toLocaleTimeString([], { hour12: false });

  return (
    <li className="flex min-w-0 items-start gap-2 border-b border-border px-4 py-1.5 last:border-0 hover:bg-surface-muted/50">
      <time dateTime={entry.at} className="shrink-0 text-text-muted num" title={entry.at}>
        {time}
      </time>
      <Badge tone={LEVEL_TONE[entry.level] ?? "neutral"} className="w-[72px] justify-center">
        {entry.level}
      </Badge>
      <div className="min-w-0 flex-1">
        <p className="whitespace-pre-wrap break-words text-text-primary">{entry.message}</p>
        <p className="truncate text-text-muted">{entry.logger}</p>
        {entry.exception ? (
          <details className="mt-1">
            <summary className="cursor-pointer text-negative">Traceback</summary>
            <pre className="scroll-thin mt-1 max-h-64 overflow-auto whitespace-pre bg-surface-muted p-2 text-text-secondary">
              {entry.exception}
            </pre>
          </details>
        ) : null}
      </div>
      {entry.request_id !== "-" ? (
        <button
          type="button"
          onClick={() => onRequest(entry.request_id)}
          title="Show every line from this request"
          className="hidden shrink-0 text-text-muted underline-offset-2 hover:text-accent hover:underline sm:inline"
        >
          {entry.request_id}
        </button>
      ) : null}
    </li>
  );
}
