"use client";

import { AlertTriangle, CheckCircle2, ChevronDown, Loader2 } from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useId, useRef, useState, type ReactNode, type RefObject } from "react";

import {
  useForecastActivity,
  useWatchedBatch,
  useWatchedRun,
} from "@/components/dashboard/forecast-run-watcher";
import { Badge, Button } from "@/components/ui/primitives";
import {
  useCancelForecastRun,
  useRetryForecastBatch,
  useRetryForecastRun,
} from "@/hooks/use-dashboard";
import {
  QUEUED_STAGES,
  STAGE_LABELS,
  queueLabel,
  runPhase,
  useElapsed,
  useStalled,
} from "@/hooks/use-forecast-progress";
import { humanizeModel } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useUiStore, type TrackedForecast } from "@/stores/ui-store";
import type { ForecastBatch, ForecastRun } from "@/types/api";

export const STALLED_COPY = "No update for a minute — still working, slower than usual";
export const LOST_RUN_COPY = "Lost track of this run";
export const LOST_BATCH_COPY = "Lost track of these forecasts";

const TOAST_INSET = "--forecast-activity-inset";
const TOAST_GAP_PX = 8;

type BadgeTone = "neutral" | "positive" | "negative" | "warning" | "accent";

interface Reach {
  details: boolean;
  otherPages: boolean;
}

function serverTime(value: string | null | undefined): number | null {
  if (!value) return null;
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? null : parsed;
}

export function runClock(run: ForecastRun | undefined): {
  startedAt: number | null;
  endedAt: number | null;
} {
  return {
    startedAt: serverTime(run?.started_at) ?? serverTime(run?.created_at),
    endedAt: serverTime(run?.completed_at),
  };
}

function batchClock(batch: ForecastBatch | undefined): {
  startedAt: number | null;
  endedAt: number | null;
} {
  if (!batch) return { startedAt: null, endedAt: null };
  const finished = batch.measures
    .map((measure) => serverTime(measure.run?.completed_at))
    .filter((time): time is number => time !== null);
  return {
    startedAt: serverTime(batch.created_at),
    endedAt: batch.state === "running" || finished.length === 0 ? null : Math.max(...finished),
  };
}

function isUnfinished(run: ForecastRun | null): run is ForecastRun {
  return run !== null && (run.status === "pending" || run.status === "running");
}

function isWaiting(run: ForecastRun): boolean {
  return run.status === "pending" || QUEUED_STAGES.has(run.stage);
}

export function useRetryTrackedRun() {
  const retry = useRetryForecastRun();

  return {
    isPending: retry.isPending,
    retry: (id: string) =>
      retry.mutate(id, {
        onSuccess: (next) => {
          const ui = useUiStore.getState();
          const wasOpen = ui.trackedDetail?.kind === "run" && ui.trackedDetail.id === id;
          ui.stopTracking("run", id);
          ui.track({ kind: "run", id: next.id, name: next.name });
          if (wasOpen) ui.openTracked("run", next.id);
        },
      }),
  };
}

function useToastInset(shell: RefObject<HTMLElement>, shown: boolean): void {
  useEffect(() => {
    const element = shell.current;
    if (!shown || !element) return;
    const root = document.documentElement;
    const measure = () =>
      root.style.setProperty(TOAST_INSET, `${element.offsetHeight + TOAST_GAP_PX}px`);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => {
      observer.disconnect();
      root.style.removeProperty(TOAST_INSET);
    };
  }, [shell, shown]);
}

function plural(count: number): string {
  return count === 1 ? "forecast" : "forecasts";
}

export function ForecastActivity({ placement }: { placement: "corner" | "dialog" }) {
  const tracked = useUiStore((state) => state.tracked);
  const modal = useUiStore((state) => state.modal);
  const lost = useForecastActivity(
    (state) =>
      Object.values(state.runs).filter((watched) => runPhase(watched.progress) === "lost").length +
      Object.values(state.batches).filter((watched) => watched.lost).length,
  );
  const [open, setOpen] = useState(false);
  const shell = useRef<HTMLDivElement>(null);
  const listId = useId();

  const shown = tracked.length > 0 && (placement === "dialog" || modal === "none");
  useToastInset(shell, shown && placement === "corner");

  if (!shown) return null;

  const unfinished = tracked.filter((item) => item.outcome === null).length;
  const working = Math.max(0, unfinished - lost);
  const failed = tracked.filter((item) => item.outcome === "failed").length;
  const finished = tracked.filter((item) => item.outcome === "completed").length;
  const cancelled = tracked.filter((item) => item.outcome === "cancelled").length;
  const summary = [
    working > 0 ? `${working} in progress` : null,
    lost > 0 ? `${lost} lost` : null,
    failed > 0 ? `${failed} failed` : null,
    finished > 0 ? `${finished} finished` : null,
    cancelled > 0 ? `${cancelled} cancelled` : null,
  ]
    .filter(Boolean)
    .join(" · ");
  const reach: Reach = {
    details: modal === "none" || modal === "configure-forecast",
    otherPages: modal === "none",
  };

  return (
    <div
      ref={shell}
      className={cn(
        placement === "corner"
          ? "fixed bottom-3 left-1/2 z-40 flex w-max max-w-[calc(100vw-24px)] -translate-x-1/2 flex-col-reverse items-center gap-1"
          : "relative",
      )}
    >
      <button
        type="button"
        aria-expanded={open}
        aria-controls={listId}
        aria-label={`Tracked ${plural(tracked.length)}: ${summary}`}
        onClick={() => setOpen(!open)}
        className={cn(
          "flex min-h-9 items-center gap-2 rounded-button border border-border bg-surface px-2.5 text-caption",
          "transition-colors duration-fast hover:bg-surface-muted fine:min-h-8",
          placement === "corner" && "shadow-popover",
        )}
      >
        {working > 0 ? (
          <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent" aria-hidden />
        ) : lost + failed > 0 ? (
          <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-negative" aria-hidden />
        ) : (
          <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-positive" aria-hidden />
        )}
        <span className="min-w-0 truncate font-medium text-text-primary">
          {placement === "corner" ? `Forecasts · ${summary}` : summary}
        </span>
        <ChevronDown
          className={cn(
            "h-3.5 w-3.5 shrink-0 text-text-muted transition-transform duration-fast",
            open !== (placement === "corner") && "rotate-180",
          )}
          aria-hidden
        />
      </button>

      {open ? (
        <ul
          id={listId}
          aria-label="Tracked forecasts"
          className={cn(
            "scroll-thin max-h-[50dvh] w-[min(20rem,calc(100vw-24px))] divide-y divide-border overflow-y-auto",
            "rounded-card border border-border bg-surface shadow-popover",
            placement === "dialog" && "absolute right-0 top-full z-10 mt-1",
          )}
        >
          {tracked.map((item) =>
            item.kind === "run" ? (
              <RunRow key={`run:${item.id}`} item={item} reach={reach} />
            ) : (
              <BatchRow key={`batch:${item.id}`} item={item} reach={reach} />
            ),
          )}
        </ul>
      ) : null}
    </div>
  );
}

function Row({
  name,
  badge,
  tone,
  elapsed,
  line,
  lineTone = "muted",
  percent,
  children,
}: {
  name: string;
  badge: string;
  tone: BadgeTone;
  elapsed: string | null;
  line: string;
  lineTone?: "muted" | "warning" | "negative";
  percent?: number;
  children: ReactNode;
}) {
  return (
    <li className="space-y-1.5 px-3 py-2.5">
      <div className="flex items-center justify-between gap-2">
        <span className="min-w-0 truncate text-meta font-medium text-text-primary">{name}</span>
        <span className="flex shrink-0 items-center gap-2">
          {elapsed ? <span className="num text-caption text-text-muted">{elapsed}</span> : null}
          <Badge tone={tone}>{badge}</Badge>
        </span>
      </div>
      {percent === undefined ? null : (
        <div
          className="h-1 w-full overflow-hidden rounded-none bg-surface-muted"
          role="progressbar"
          aria-label={`${name} progress`}
          aria-valuenow={percent}
          aria-valuemin={0}
          aria-valuemax={100}
        >
          <div
            className="h-full rounded-none bg-accent transition-[width] duration-300"
            style={{ width: `${Math.max(percent, 3)}%` }}
          />
        </div>
      )}
      <p
        className={cn(
          "text-caption",
          lineTone === "warning"
            ? "text-warning"
            : lineTone === "negative"
              ? "text-negative"
              : "text-text-muted",
        )}
      >
        {line}
      </p>
      <div className="flex flex-wrap items-center gap-1.5">{children}</div>
    </li>
  );
}

function CancelSteps({
  question,
  pending,
  onCancel,
}: {
  question: string;
  pending: boolean;
  onCancel: () => void;
}) {
  const [confirming, setConfirming] = useState(false);

  if (!confirming) {
    return (
      <Button size="sm" variant="ghost" onClick={() => setConfirming(true)}>
        Cancel
      </Button>
    );
  }
  return (
    <span role="alertdialog" aria-label={question} className="flex flex-wrap items-center gap-1.5">
      <span className="text-caption font-medium text-negative">{question}</span>
      <Button size="sm" variant="ghost" onClick={() => setConfirming(false)}>
        Keep running
      </Button>
      <Button
        size="sm"
        variant="danger"
        loading={pending}
        onClick={() => {
          onCancel();
          setConfirming(false);
        }}
      >
        Yes, cancel it
      </Button>
    </span>
  );
}

function RunRow({ item, reach }: { item: TrackedForecast; reach: Reach }) {
  const { progress, run } = useWatchedRun(item.id);
  const openTracked = useUiStore((state) => state.openTracked);
  const stopTracking = useUiStore((state) => state.stopTracking);
  const setRunId = useUiStore((state) => state.setRunId);
  const router = useRouter();
  const pathname = usePathname();
  const openReports = () => router.push("/reports");
  const cancel = useCancelForecastRun();
  const retried = useRetryTrackedRun();

  const phase = runPhase(progress);
  const going = phase === "queued" || phase === "running";
  const stalled = useStalled(progress.heardAt, phase === "running");
  const { startedAt, endedAt } = runClock(run);
  const elapsed = useElapsed(startedAt, going, endedAt);
  const percent = Math.round(progress.progress * 100);
  const name = run?.name ?? item.name ?? "Forecast";

  const stop = (
    <Button size="sm" variant="ghost" onClick={() => stopTracking("run", item.id)}>
      Stop watching
    </Button>
  );
  const details = reach.details ? (
    <Button size="sm" onClick={() => openTracked("run", item.id)}>
      Details
    </Button>
  ) : null;
  const retry = (
    <Button size="sm" loading={retried.isPending} onClick={() => retried.retry(item.id)}>
      Retry
    </Button>
  );

  if (phase === "lost") {
    return (
      <Row name={name} badge="Lost" tone="warning" elapsed={null} line={LOST_RUN_COPY} lineTone="warning">
        {reach.otherPages ? (
          <Button size="sm" onClick={openReports}>
            Open in Reports
          </Button>
        ) : (
          details
        )}
        {stop}
      </Row>
    );
  }

  if (phase === "completed") {
    return (
      <Row
        name={name}
        badge="Completed"
        tone="positive"
        elapsed={elapsed}
        line={
          run?.selected_model
            ? `${humanizeModel(run.selected_model)} won the backtest`
            : (STAGE_LABELS.complete ?? "Complete")
        }
      >
        {reach.otherPages ? (
          <Button
            size="sm"
            onClick={() => {
              setRunId(item.id);
              stopTracking("run", item.id);
              if (pathname !== "/dashboard") router.push("/dashboard");
            }}
          >
            View forecast
          </Button>
        ) : (
          details
        )}
        {stop}
      </Row>
    );
  }

  if (phase === "cancelled") {
    return (
      <Row
        name={name}
        badge="Cancelled"
        tone="neutral"
        elapsed={elapsed}
        line="Stopped before it finished"
      >
        {details}
        {retry}
        {stop}
      </Row>
    );
  }

  if (phase === "failed") {
    return (
      <Row
        name={name}
        badge="Failed"
        tone="negative"
        elapsed={elapsed}
        line={progress.error ?? run?.error_message ?? "The run did not finish."}
        lineTone="negative"
      >
        {details}
        {retry}
        {stop}
      </Row>
    );
  }

  return (
    <Row
      name={name}
      badge={phase === "queued" ? queueLabel(progress.queueAhead) : `${percent}%`}
      tone={phase === "queued" ? "neutral" : "accent"}
      elapsed={elapsed}
      percent={phase === "running" ? percent : undefined}
      line={
        phase === "queued"
          ? "Starts when a model worker is free"
          : stalled
            ? STALLED_COPY
            : (STAGE_LABELS[progress.stage] ?? progress.stage)
      }
      lineTone={stalled ? "warning" : "muted"}
    >
      {details}
      <CancelSteps
        question="Cancel this forecast?"
        pending={cancel.isPending}
        onCancel={() => cancel.mutate(item.id)}
      />
      {stop}
    </Row>
  );
}

function BatchRow({ item, reach }: { item: TrackedForecast; reach: Reach }) {
  const { batch, lost, heardAt } = useWatchedBatch(item.id);
  const openTracked = useUiStore((state) => state.openTracked);
  const stopTracking = useUiStore((state) => state.stopTracking);
  const router = useRouter();
  const cancel = useCancelForecastRun();
  const retry = useRetryForecastBatch();

  const unfinished = (batch?.measures ?? []).map((measure) => measure.run).filter(isUnfinished);
  const running = batch?.state === "running";
  const waiting = running && unfinished.length > 0 && unfinished.every(isWaiting);
  const stalled = useStalled(heardAt, running && !waiting);
  const { startedAt, endedAt } = batchClock(batch);
  const elapsed = useElapsed(startedAt, running, endedAt);
  const name = batch?.name ?? item.name ?? "Forecasts";

  const stop = (
    <Button size="sm" variant="ghost" onClick={() => stopTracking("batch", item.id)}>
      Stop watching
    </Button>
  );
  const details = reach.details ? (
    <Button size="sm" onClick={() => openTracked("batch", item.id)}>
      Details
    </Button>
  ) : null;

  if (lost) {
    return (
      <Row name={name} badge="Lost" tone="warning" elapsed={null} line={LOST_BATCH_COPY} lineTone="warning">
        {reach.otherPages ? (
          <Button size="sm" onClick={() => router.push("/reports")}>
            Open in Reports
          </Button>
        ) : (
          details
        )}
        {stop}
      </Row>
    );
  }

  if (!batch) {
    return (
      <Row name={name} badge="Queued" tone="neutral" elapsed={null} line="Starting">
        {stop}
      </Row>
    );
  }

  const { all, completed, failed, active } = batch.counts;
  const tally = `${completed} of ${all} finished${failed ? ` · ${failed} failed` : ""}${
    active ? ` · ${active} running` : ""
  }`;

  if (running) {
    const ahead = Math.min(
      ...batch.measures
        .filter((measure) => isUnfinished(measure.run))
        .map((measure) => measure.queue_ahead ?? Number.POSITIVE_INFINITY),
    );
    return (
      <Row
        name={name}
        badge={waiting ? queueLabel(Number.isFinite(ahead) ? ahead : null) : `${completed} of ${all}`}
        tone={waiting ? "neutral" : "accent"}
        elapsed={elapsed}
        percent={waiting ? undefined : Math.round((completed / Math.max(all, 1)) * 100)}
        line={stalled ? STALLED_COPY : tally}
        lineTone={stalled ? "warning" : "muted"}
      >
        {details}
        {unfinished.length > 0 ? (
          <CancelSteps
            question="Cancel these forecasts?"
            pending={cancel.isPending}
            onCancel={() => unfinished.forEach((run) => cancel.mutate(run.id))}
          />
        ) : null}
        {stop}
      </Row>
    );
  }

  return (
    <Row
      name={name}
      badge={batch.state === "completed" ? "Completed" : `${failed} failed`}
      tone={batch.state === "completed" ? "positive" : "negative"}
      elapsed={elapsed}
      line={tally}
      lineTone={batch.state === "completed" ? "muted" : "negative"}
    >
      {details}
      {failed > 0 ? (
        <Button size="sm" loading={retry.isPending} onClick={() => retry.mutate(item.id)}>
          Retry failed
        </Button>
      ) : null}
      {stop}
    </Row>
  );
}
