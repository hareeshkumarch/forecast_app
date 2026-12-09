"use client";

import { History, Search } from "lucide-react";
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
import { Select } from "@/components/ui/select";
import { useDataAudit } from "@/hooks/use-dashboard";
import { useDebounced } from "@/hooks/use-debounced";
import { pageRange } from "@/hooks/use-paged";
import { formatRelativeTime, humanizeKey } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { AuditOutcome, DataAuditEntry } from "@/types/api";

const PAGE_SIZE = 25;

const OUTCOME_TONE: Record<AuditOutcome, "positive" | "warning" | "negative"> = {
  succeeded: "positive",
  refused: "warning",
  failed: "negative",
};

const OUTCOMES: { value: AuditOutcome | "all"; label: string }[] = [
  { value: "all", label: "Any outcome" },
  { value: "succeeded", label: "Succeeded" },
  { value: "refused", label: "Refused" },
  { value: "failed", label: "Failed" },
];

function describe(entry: DataAuditEntry): string {
  const subject = entry.resource_name ? `“${entry.resource_name}”` : (entry.resource_id ?? "");
  const resource = humanizeKey(entry.resource_type).toLowerCase();
  return `${humanizeKey(entry.action)} ${resource} ${subject}`.trim();
}

function shown(value: unknown): string {
  return Array.isArray(value) ? value.join(", ") : String(value);
}

function details(entry: DataAuditEntry): string {
  return Object.entries(entry.detail ?? {})
    .filter(([, value]) => value !== null && value !== "" && shown(value) !== "")
    .map(([key, value]) => `${humanizeKey(key)}: ${shown(value)}`)
    .join(" · ");
}

export function DataChanges() {
  const [resourceType, setResourceType] = useState("all");
  const [outcome, setOutcome] = useState<AuditOutcome | "all">("all");
  const [actor, setActor] = useState("");
  const [page, setPage] = useState(0);
  const settledActor = useDebounced(actor.trim(), 250);

  const { data, isPending, isError, error, refetch, isPlaceholderData } = useDataAudit({
    resource_type: resourceType === "all" ? undefined : resourceType,
    outcome: outcome === "all" ? undefined : outcome,
    actor: settledActor || undefined,
    limit: PAGE_SIZE,
    offset: page * PAGE_SIZE,
  });

  function change<T>(set: (value: T) => void) {
    return (value: T) => {
      set(value);
      setPage(0);
    };
  }

  const rows = data?.rows ?? [];
  const total = data?.total ?? 0;
  const types = [
    { value: "all", label: "Everything" },
    ...(data?.resource_types ?? []).map((type) => ({ value: type, label: humanizeKey(type) })),
  ];

  return (
    <Card className="mt-4 overflow-hidden">
      <PanelHeader
        title="Data changes"
        subtitle={`Every change to data, mappings, connectors and forecasts${
          data ? ` in the ${data.workspace} workspace` : ""
        }, refused attempts included. Credentials are never recorded.`}
      />

      <div className="flex flex-wrap items-center gap-2 border-t border-border px-4 py-3">
        <Select
          value={resourceType}
          onChange={change(setResourceType)}
          options={types}
          label="What changed"
          className="w-[168px]"
        />
        <Select
          value={outcome}
          onChange={change(setOutcome)}
          options={OUTCOMES}
          label="Outcome"
          className="w-[148px]"
        />
        <div className="relative min-w-0 flex-1 sm:max-w-xs">
          <Search
            className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-text-muted"
            aria-hidden
          />
          <Input
            value={actor}
            onChange={(event) => change(setActor)(event.target.value)}
            placeholder="Who made it"
            aria-label="Filter by who made the change"
            className="pl-8"
          />
        </div>
      </div>

      {isPending ? (
        <div className="space-y-2 px-4 pb-4" aria-hidden>
          {Array.from({ length: 4 }).map((_, index) => (
            <Skeleton key={index} className="h-12 w-full" />
          ))}
        </div>
      ) : isError ? (
        <ErrorState error={error} onRetry={() => void refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState
          icon={History}
          title="Nothing recorded"
          message="No change matches these filters yet."
        />
      ) : (
        <>
          <ul
            className={cn(
              "divide-y divide-border border-t border-border",
              isPlaceholderData && "opacity-60 transition-opacity",
            )}
            aria-label="Recorded data changes"
          >
            {rows.map((entry) => (
              <li
                key={entry.id}
                className="flex flex-wrap items-start justify-between gap-2 px-4 py-2.5"
              >
                <div className="min-w-0">
                  <p className="truncate text-meta font-medium text-text-primary">
                    {describe(entry)}
                  </p>
                  <p className="text-caption text-text-muted">
                    <time dateTime={entry.at} title={new Date(entry.at).toLocaleString()}>
                      {formatRelativeTime(entry.at)}
                    </time>
                    {" · "}
                    {entry.actor_email ??
                      (entry.action === "finish" ? "The forecast worker" : "No sign-in")}
                    {entry.status_code ? ` · HTTP ${entry.status_code}` : ""}
                  </p>
                  {details(entry) ? (
                    <p className="mt-0.5 break-words text-caption text-text-secondary">
                      {details(entry)}
                    </p>
                  ) : null}
                </div>
                <Badge tone={OUTCOME_TONE[entry.outcome]}>{humanizeKey(entry.outcome)}</Badge>
              </li>
            ))}
          </ul>

          {total > PAGE_SIZE ? (
            <div className="flex items-center justify-between gap-3 border-t border-border px-4 py-3">
              <p className="text-caption text-text-muted num">
                {pageRange(data?.offset ?? 0, rows.length, total)}
              </p>
              <div className="flex items-center gap-1.5">
                <Button
                  size="sm"
                  disabled={page === 0}
                  onClick={() => setPage((current) => Math.max(0, current - 1))}
                >
                  Previous
                </Button>
                <Button
                  size="sm"
                  disabled={(page + 1) * PAGE_SIZE >= total}
                  onClick={() => setPage((current) => current + 1)}
                >
                  Next
                </Button>
              </div>
            </div>
          ) : null}
        </>
      )}
    </Card>
  );
}
