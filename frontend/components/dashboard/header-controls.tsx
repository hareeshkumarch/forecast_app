"use client";

import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import * as Popover from "@radix-ui/react-popover";
import { Calendar, Check, ChevronDown, Download, History, RotateCcw, SlidersHorizontal } from "lucide-react";
import { useId, useState } from "react";

import { Button, Field, Input, MENU_CONTENT, MENU_ITEM } from "@/components/ui/primitives";
import { Select } from "@/components/ui/select";
import {
  downloadExport,
  PICKER_LIMIT,
  useForecastRuns,
  useHealth,
  useSummary,
} from "@/hooks/use-dashboard";
import { FORECAST_VIEW_LABELS, formatDated, formatDateRange, formatRelativeTime, humanizeModel } from "@/lib/format";
import { labelGranularity, periodWindowEnd, periodWord, rangeFrequency } from "@/lib/periods";
import { cn } from "@/lib/utils";
import { useDashboardFilters, useHasDashboardFilters, useUiStore } from "@/stores/ui-store";
import type { ExportFormat, ForecastRun, ForecastView } from "@/types/api";

const LATEST_RUN = "__latest__";

const RUN_MENU_SIZE = 8;

const MENU_CHOICE = cn(MENU_ITEM, "data-[state=checked]:bg-accent-soft");

const MENU_NOTE = "px-2 pb-1 pt-1.5 text-caption text-text-muted";

function ChosenMark() {
  return (
    <span className="flex h-4 w-3.5 shrink-0 items-center justify-center">
      <DropdownMenu.ItemIndicator>
        <Check className="h-3.5 w-3.5 text-accent" aria-hidden />
      </DropdownMenu.ItemIndicator>
    </span>
  );
}

interface ViewOption {
  value: ForecastView;
  label: string;
  description: string;
}

const DEFAULT_VIEW: ViewOption = {
  value: "base",
  label: FORECAST_VIEW_LABELS.base,
  description: "Most likely outcome",
};

const VIEWS: ViewOption[] = [
  DEFAULT_VIEW,
  { value: "best", label: FORECAST_VIEW_LABELS.best, description: "Upper 95% scenario" },
  { value: "worst", label: FORECAST_VIEW_LABELS.worst, description: "Lower 95% scenario" },
];

const EXPORT_FORMATS: { value: ExportFormat; label: string; hint: string }[] = [
  { value: "csv", label: "CSV", hint: "Every period, to work on further" },
  { value: "pdf", label: "PDF report", hint: "The horizon and breakdowns, to circulate" },
];

const PRESET_COUNTS = [3, 6, 12] as const;

const TRIGGER = cn(
  "inline-flex h-11 min-w-11 max-w-[190px] items-center gap-1.5 whitespace-nowrap rounded-button border border-border bg-surface px-2.5 fine:h-8 fine:min-w-0",
  "text-meta text-text-primary",
  "transition-colors duration-fast hover:border-border-strong hover:bg-surface-muted",
);

const FILTER_POPOVER = "scroll-thin z-50 max-h-[var(--radix-popover-content-available-height)] max-w-[calc(100vw-16px)] overflow-y-auto overscroll-contain rounded-card border border-border bg-surface shadow-popover";

function useActiveRun(): ForecastRun | null {
  const { data: summary } = useSummary({ retainData: true });
  const { data: runs } = useForecastRuns({ limit: PICKER_LIMIT });
  return runs?.rows.find((run) => run.id === summary?.run_id) ?? null;
}

function runLabel(run: ForecastRun): string {
  const when = new Date(run.created_at);
  const date = Number.isNaN(when.getTime())
    ? ""
    : when.toLocaleDateString("en-US", { month: "short", day: "numeric" });
  return `${run.name}${date ? ` · ${date}` : ""}`;
}

export function RunControl({ className }: { className?: string }) {
  const { data: runs } = useForecastRuns({ limit: PICKER_LIMIT });
  const { data: summary } = useSummary();
  const pinnedRunId = useUiStore((state) => state.runId);
  const setRunId = useUiStore((state) => state.setRunId);

  const completed = (runs?.rows ?? []).filter((run) => run.status === "completed");
  const newest = completed.slice(0, RUN_MENU_SIZE);
  const pinned = completed.find((run) => run.id === pinnedRunId);
  const pinnedIsListed = newest.some((run) => run.id === pinnedRunId);
  const pinnedName =
    pinned?.name ?? (summary?.run_id === pinnedRunId ? summary?.run_name : null) ?? "Selected run";
  const label = pinnedRunId ? pinnedName : summary?.run_name ?? "Latest run";
  const completedTotal = Math.max(runs?.counts.completed ?? 0, completed.length);

  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <button type="button" className={cn(TRIGGER, className)} disabled={completed.length === 0}>
          <History className="h-3.5 w-3.5 shrink-0 text-text-muted" aria-hidden />
          <span className="truncate">{label}</span>
          <ChevronDown className="h-3.5 w-3.5 shrink-0 text-text-muted" aria-hidden />
        </button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content align="end" sideOffset={6} className={cn(MENU_CONTENT, "max-w-[280px]")}>
          <DropdownMenu.RadioGroup
            value={pinnedRunId ?? LATEST_RUN}
            onValueChange={(next) => setRunId(next === LATEST_RUN ? null : next)}
          >
            <DropdownMenu.RadioItem value={LATEST_RUN} className={MENU_CHOICE}>
              <ChosenMark />
              <span className="font-medium">Latest run</span>
              <span className="ml-auto text-caption text-text-muted">Default</span>
            </DropdownMenu.RadioItem>

            {completed.length > 0 ? <DropdownMenu.Separator className="my-1 h-px bg-border" /> : null}

            {newest.map((run) => (
              <DropdownMenu.RadioItem key={run.id} value={run.id} className={MENU_CHOICE}>
                <ChosenMark />
                <span className="min-w-0 flex-1 truncate">{runLabel(run)}</span>
                <span className="shrink-0 text-caption text-text-muted">
                  {humanizeModel(run.selected_model)}
                </span>
              </DropdownMenu.RadioItem>
            ))}

            {completedTotal > newest.length ? (
              <DropdownMenu.Label className={MENU_NOTE}>
                {`Showing the ${newest.length} newest of ${completedTotal}`}
              </DropdownMenu.Label>
            ) : null}

            {pinnedRunId && !pinnedIsListed ? (
              <DropdownMenu.RadioItem value={pinnedRunId} className={MENU_CHOICE}>
                <ChosenMark />
                <span className="min-w-0 flex-1 truncate">{pinned ? runLabel(pinned) : pinnedName}</span>
                <span className="shrink-0 text-caption text-text-muted">
                  {pinned ? humanizeModel(pinned.selected_model) : "Older run"}
                </span>
              </DropdownMenu.RadioItem>
            ) : null}
          </DropdownMenu.RadioGroup>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

export function ScenarioControl({ className }: { className?: string }) {
  const view = useUiStore((state) => state.view);
  const setView = useUiStore((state) => state.setView);
  const active = VIEWS.find((item) => item.value === view) ?? DEFAULT_VIEW;

  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <button type="button" className={cn(TRIGGER, "font-medium", className)}>
          <span className="truncate">{active.label}</span>
          <ChevronDown className="h-3.5 w-3.5 shrink-0 text-text-muted" aria-hidden />
        </button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content align="end" sideOffset={6} className={MENU_CONTENT}>
          <DropdownMenu.RadioGroup
            value={view}
            onValueChange={(next) => setView(next as ForecastView)}
          >
            {VIEWS.map((item) => (
              <DropdownMenu.RadioItem
                key={item.value}
                value={item.value}
                className={cn(MENU_CHOICE, "items-start")}
              >
                <ChosenMark />
                <span className="min-w-0">
                  <span className="block font-medium">{item.label}</span>
                  <span className="block text-caption text-text-muted">{item.description}</span>
                </span>
              </DropdownMenu.RadioItem>
            ))}
          </DropdownMenu.RadioGroup>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

export function RangeControl({ className }: { className?: string }) {
  const rangeStart = useUiStore((state) => state.rangeStart);
  const rangeEnd = useUiStore((state) => state.rangeEnd);
  const { data: summary } = useSummary({ retainData: true });
  const run = useActiveRun();

  const granularity = labelGranularity(rangeFrequency(run?.frequency ?? "monthly"));
  let label = formatDateRange(summary?.range_start ?? null, summary?.range_end ?? null, granularity);
  if (rangeStart && rangeEnd) label = formatDateRange(rangeStart, rangeEnd, granularity);
  else if (rangeStart) label = `From ${formatDated(rangeStart, granularity)}`;
  else if (rangeEnd) label = `To ${formatDated(rangeEnd, granularity)}`;

  return (
    <Popover.Root>
      <Popover.Trigger asChild>
        <button type="button" aria-label={`Forecast window, ${label}`} className={cn(TRIGGER, className)}>
          <Calendar className="h-3.5 w-3.5 shrink-0 text-text-muted" aria-hidden />
          <span className="truncate">{label}</span>
          <ChevronDown className="h-3.5 w-3.5 shrink-0 text-text-muted" aria-hidden />
        </button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          align="end"
          sideOffset={6}
          collisionPadding={8}
          className={cn(FILTER_POPOVER, "w-[290px] p-2")}
        >
          <RangeFields />
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}

function RangeFields({ showReset = false }: { showReset?: boolean }) {
  const rangeStart = useUiStore((state) => state.rangeStart);
  const rangeEnd = useUiStore((state) => state.rangeEnd);
  const setRange = useUiStore((state) => state.setRange);
  const resetFilters = useUiStore((state) => state.resetDashboardFilters);
  const dirty = useHasDashboardFilters();
  const { data: summary } = useSummary();
  const run = useActiveRun();
  const [draft, setDraft] = useState<{ start: string; end: string } | null>(null);
  const errorId = useId();
  const start = draft?.start ?? rangeStart ?? "";
  const end = draft?.end ?? rangeEnd ?? "";
  const reversed = Boolean(start && end && start > end);
  const edited = start !== (rangeStart ?? "") || end !== (rangeEnd ?? "");

  const frequency = rangeFrequency(run?.frequency ?? "monthly");
  const unit = periodWord(frequency, 2);
  const presetStart = summary?.range_start?.slice(0, 10);

  function applyRange(start: string | null, end: string | null) {
    setDraft(null);
    setRange(start, end);
  }
  const fieldClass = "min-w-0 px-1.5 text-caption";
  const presetClass = "min-h-11 rounded-button px-1.5 py-1 text-meta text-text-primary transition-colors duration-fast hover:bg-surface-muted disabled:text-text-muted fine:min-h-8";

  return (
    <>
      <p className="px-1.5 pb-1.5 text-caption font-medium text-text-muted">Forecast window</p>
      <div className="grid grid-cols-2 gap-1">
        <button
          type="button"
          onClick={() => applyRange(null, null)}
          className={presetClass}
        >
          Full forecast horizon
        </button>
        {PRESET_COUNTS.map((count) => (
          <button
            key={count}
            type="button"
            onClick={() => presetStart && applyRange(presetStart, periodWindowEnd(presetStart, count, frequency))}
            disabled={!presetStart}
            className={presetClass}
          >
            {`Next ${count} ${unit}`}
          </button>
        ))}
      </div>
      <form
        className="mt-2 space-y-2 border-t border-border pt-2"
        onSubmit={(event) => {
          event.preventDefault();
          if (!reversed && edited) applyRange(start || null, end || null);
        }}
      >
        <div className="grid grid-cols-2 gap-2">
          <Field label="From">
            <Input
              type="date"
              value={start}
              onChange={(event) => setDraft({ start: event.target.value, end })}
              aria-invalid={reversed || undefined}
              aria-describedby={reversed ? errorId : undefined}
              className={fieldClass}
            />
          </Field>
          <Field label="To">
            <Input
              type="date"
              value={end}
              onChange={(event) => setDraft({ start, end: event.target.value })}
              aria-invalid={reversed || undefined}
              aria-describedby={reversed ? errorId : undefined}
              className={fieldClass}
            />
          </Field>
        </div>
        {reversed ? <p id={errorId} role="alert" className="text-caption text-negative">From must be on or before To.</p> : null}
        <Button type="submit" variant="primary" size="sm" disabled={reversed || !edited} className="w-full">
          Apply dates
        </Button>
        {showReset ? (
          <Button
            type="button"
            size="sm"
            icon={RotateCcw}
            onClick={() => { setDraft(null); resetFilters(); }}
            disabled={!dirty && !edited}
            className="w-full"
          >
            Reset dashboard filters
          </Button>
        ) : null}
      </form>
    </>
  );
}

export function CompactFilters() {
  const filters = useDashboardFilters();
  const view = filters.view;
  const setView = useUiStore((state) => state.setView);
  const pinnedRunId = filters.runId;
  const setRunId = useUiStore((state) => state.setRunId);
  const { data: runs } = useForecastRuns({ limit: PICKER_LIMIT });

  const completed = (runs?.rows ?? []).filter((run) => run.status === "completed");
  const pinnedIsListed = completed.some((run) => run.id === pinnedRunId);
  const dirty = useHasDashboardFilters();

  return (
    <Popover.Root>
      <Popover.Trigger asChild>
        <button
          type="button"
          aria-label={dirty ? "Filters (active)" : "Filters"}
          className={cn(TRIGGER, "px-2", dirty && "border-accent bg-accent-soft")}
        >
          <SlidersHorizontal className="h-4 w-4 text-text-secondary" aria-hidden />
          Filters
          {dirty ? <span className="size-1.5 rounded-full bg-accent" aria-hidden /> : null}
        </button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          align="end"
          sideOffset={6}
          collisionPadding={8}
          className={cn(FILTER_POPOVER, "w-[290px] space-y-3 p-3")}
        >
          <Field label="Forecast run">
            <Select
              value={pinnedRunId ?? LATEST_RUN}
              onChange={(next) => setRunId(next === LATEST_RUN ? null : next)}
              options={[
                { value: LATEST_RUN, label: "Latest run", hint: "Follows the newest completed run" },
                ...completed.map((run) => ({ value: run.id, label: runLabel(run) })),
                ...(pinnedRunId && !pinnedIsListed
                  ? [{ value: pinnedRunId, label: "Selected run", hint: "Older run" }]
                  : []),
              ]}
            />
          </Field>

          <Field label="Scenario">
            <Select
              value={view}
              onChange={setView}
              options={VIEWS.map((item) => ({
                value: item.value,
                label: item.label,
                hint: item.description,
              }))}
            />
          </Field>

          <div className="border-t border-border pt-1">
            <RangeFields showReset />
          </div>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}

export function ResetFiltersControl() {
  const resetFilters = useUiStore((state) => state.resetDashboardFilters);
  const dirty = useHasDashboardFilters();

  return (
    <button
      type="button"
      onClick={resetFilters}
      aria-label="Reset dashboard filters"
      title="Reset dashboard filters"
      disabled={!dirty}
      className={cn(TRIGGER, "px-2 disabled:cursor-not-allowed disabled:opacity-45")}
    >
      <RotateCcw className="h-3.5 w-3.5 text-text-muted" aria-hidden />
      Reset
    </button>
  );
}

export function ExportControl() {
  const { data: summary } = useSummary();
  const runId = summary?.run_id ?? null;

  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <button
          type="button"
          aria-label="Export"
          title={runId ? "Export this run" : "Run a forecast to enable exports"}
          disabled={!runId}
          className={cn(TRIGGER, "gap-1.5 px-2 disabled:opacity-60 sm:px-2.5")}
        >
          <Download className="h-4 w-4 shrink-0 text-text-secondary" aria-hidden />
          <span className="hidden sm:inline">Export</span>
          <ChevronDown className="hidden h-3.5 w-3.5 text-text-muted sm:block" aria-hidden />
        </button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content align="end" sideOffset={6} className={MENU_CONTENT}>
          {EXPORT_FORMATS.map((format) => (
            <DropdownMenu.Item
              key={format.value}
              disabled={!runId}
              onSelect={() => runId && downloadExport(runId, format.value)}
              className={MENU_ITEM}
            >
              <span className="font-medium">{format.label}</span>
              <span className="ml-auto text-caption text-text-muted">{format.hint}</span>
            </DropdownMenu.Item>
          ))}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

export function StatusControl() {
  const { data, isLoading, isError, dataUpdatedAt } = useHealth();

  const tone = isError
    ? { dot: "bg-negative", label: "Offline" }
    : isLoading
      ? { dot: "bg-border-strong", label: "Checking" }
      : data?.status === "ok"
        ? { dot: "bg-positive", label: "Healthy" }
        : { dot: "bg-warning", label: "Degraded" };

  return (
    <Popover.Root>
      <Popover.Trigger asChild>
        <button
          type="button"
          aria-label={`API status: ${tone.label}`}
          title={`API status: ${tone.label}`}
          className={cn(TRIGGER, "gap-1.5 px-2 sm:px-2.5")}
        >
          <span className={cn("h-1.5 w-1.5 shrink-0 rounded-full", tone.dot)} aria-hidden />
          <span className="hidden md:inline">{tone.label}</span>
        </button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          align="end"
          sideOffset={6}
          collisionPadding={8}
          className="z-50 w-[260px] max-w-[calc(100vw-16px)] rounded-card border border-border bg-surface p-3 shadow-popover"
        >
          <p className="text-caption font-semibold text-text-primary">API status</p>

          {isError ? (
            <p className="mt-1.5 text-caption text-negative">
              The API is not reachable. Start the backend, then reload.
            </p>
          ) : (
            <dl className="mt-2 space-y-1.5">
              <StatusRow label="Service" value={data?.status ?? "…"} />
              <StatusRow label="Database" value={data?.database ?? "…"} />
              <StatusRow
                label="Storage"
                value={data ? (data.storage_writable ? "writable" : "read-only") : "…"}
              />
              <StatusRow label="Forecast workers" value={data ? String(data.forecast_workers) : "…"} />
              <StatusRow label="Upload limit" value={data ? `${data.max_upload_mb} MB` : "…"} />
              <StatusRow
                label="Checked"
                value={dataUpdatedAt ? formatRelativeTime(new Date(dataUpdatedAt).toISOString()) : "…"}
              />
            </dl>
          )}

          {data?.using_default_credential_key ? (
            <p className="mt-2 rounded-panel border border-warning-border bg-warning-soft px-2 py-1.5 text-caption text-warning">
              Connector credentials are encrypted with the default development
              key. Set CREDENTIAL_SECRET_KEY before storing anything real.
            </p>
          ) : null}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}

function StatusRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between gap-3">
      <dt className="text-caption text-text-secondary">{label}</dt>
      <dd className="truncate text-caption font-medium text-text-primary">{value}</dd>
    </div>
  );
}
