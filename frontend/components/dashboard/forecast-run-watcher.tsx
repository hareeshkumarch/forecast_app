"use client";

import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { create } from "zustand";

import {
  useForecastBatch,
  useForecastRun,
  useRefreshDashboard,
  useRetryForecastBatch,
} from "@/hooks/use-dashboard";
import {
  IDLE_PROGRESS,
  type ForecastProgress,
  useForecastProgress,
} from "@/hooks/use-forecast-progress";
import { humanizeModel } from "@/lib/format";
import { toast } from "@/stores/toast-store";
import { useUiStore } from "@/stores/ui-store";
import type { ForecastBatch, ForecastProgressEvent, ForecastRun } from "@/types/api";

export interface WatchedRun {
  progress: ForecastProgress;
  run: ForecastRun | undefined;
}

export interface WatchedBatch {
  batch: ForecastBatch | undefined;
  lost: boolean;
  heardAt: number | null;
}

interface ForecastActivity {
  runs: Record<string, WatchedRun>;
  batches: Record<string, WatchedBatch>;
}

export const useForecastActivity = create<ForecastActivity>(() => ({ runs: {}, batches: {} }));

const UNSEEN_RUN: WatchedRun = { progress: IDLE_PROGRESS, run: undefined };
const UNSEEN_BATCH: WatchedBatch = { batch: undefined, lost: false, heardAt: null };

export function useWatchedRun(id: string | null): WatchedRun {
  return useForecastActivity((state) => (id ? state.runs[id] : undefined)) ?? UNSEEN_RUN;
}

export function useWatchedBatch(id: string | null): WatchedBatch {
  return useForecastActivity((state) => (id ? state.batches[id] : undefined)) ?? UNSEEN_BATCH;
}

function without<T>(entries: Record<string, T>, id: string): Record<string, T> {
  const kept = { ...entries };
  delete kept[id];
  return kept;
}

function RunWatcher({
  id,
  live,
  onSettled,
}: {
  id: string;
  live: boolean;
  onSettled: (event: ForecastProgressEvent) => void;
}) {
  const progress = useForecastProgress(id, onSettled, { live });
  const { data: run, refetch } = useForecastRun(id);

  const { status } = progress;
  const knownStatus = useRef(status);
  useEffect(() => {
    if (knownStatus.current === status) return;
    knownStatus.current = status;
    void refetch();
  }, [status, refetch]);

  useEffect(() => {
    useForecastActivity.setState((state) => ({ runs: { ...state.runs, [id]: { progress, run } } }));
  }, [id, progress, run]);

  useEffect(
    () => () => useForecastActivity.setState((state) => ({ runs: without(state.runs, id) })),
    [id],
  );

  return null;
}

function BatchWatcher({ id }: { id: string }) {
  const { data: batch, isError: lost } = useForecastBatch(id);
  const { mutate: retryFailed } = useRetryForecastBatch();
  const refreshDashboard = useRefreshDashboard();
  const refresh = useRef(refreshDashboard);
  refresh.current = refreshDashboard;

  const pulse =
    batch?.measures
      .map(({ run }) =>
        [run?.status, run?.stage, run?.progress, run?.progress_updated_at].join(":"),
      )
      .join("|") ?? null;
  const [heardAt, setHeardAt] = useState<number | null>(null);
  useEffect(() => {
    if (pulse !== null) setHeardAt(Date.now());
  }, [pulse]);

  useEffect(() => {
    useForecastActivity.setState((state) => ({
      batches: { ...state.batches, [id]: { batch, lost, heardAt } },
    }));
  }, [id, batch, lost, heardAt]);

  useEffect(
    () => () => useForecastActivity.setState((state) => ({ batches: without(state.batches, id) })),
    [id],
  );

  useEffect(() => {
    if (!batch) return;
    const ui = useUiStore.getState();
    const tracked = ui.tracked.find((item) => item.kind === "batch" && item.id === id);
    if (!tracked) return;
    if (batch.state === "running") {
      ui.resumeTracked("batch", id);
      return;
    }
    if (tracked.outcome !== null) return;

    ui.settleTracked("batch", id, batch.state === "completed" ? "completed" : "failed");
    refresh.current();

    const { all, completed, failed } = batch.counts;
    if (batch.state === "completed") {
      toast.action(
        "success",
        batch.name,
        { label: "Show details", onClick: () => useUiStore.getState().openTracked("batch", id) },
        `${completed} of ${all} finished`,
      );
      return;
    }
    toast.action(
      "error",
      batch.name,
      { label: "Retry failed", onClick: () => retryFailed(id) },
      `${completed} finished · ${failed} failed`,
    );
  }, [batch, id, retryFailed]);

  return null;
}

export function ForecastRunProvider({ children }: { children: ReactNode }) {
  const tracked = useUiStore((state) => state.tracked);
  const liveRunId = useUiStore((state) => state.activeRunId);
  const refreshDashboard = useRefreshDashboard();
  const router = useRouter();
  const pathname = usePathname();

  const pathnameRef = useRef(pathname);
  pathnameRef.current = pathname;

  function announce(event: ForecastProgressEvent) {
    const id = event.run_id;
    const ui = useUiStore.getState();
    const run = ui.tracked.find((item) => item.kind === "run" && item.id === id);
    if (!run || run.outcome !== null) return;

    const name = run.name ?? useForecastActivity.getState().runs[id]?.run?.name ?? null;
    const named = (text: string) => (name ? `${name} · ${text}` : text);

    if (event.status === "completed") {
      ui.settleTracked("run", id, "completed");
      ui.setRunId(id);
      refreshDashboard();

      toast.action(
        "success",
        "Forecast complete",
        {
          label: pathnameRef.current === "/dashboard" ? "See the numbers" : "View forecast",
          onClick: () => {
            const latest = useUiStore.getState();
            latest.setRunId(id);
            latest.stopTracking("run", id);
            latest.closeModal();
            if (pathnameRef.current !== "/dashboard") router.push("/dashboard");
          },
        },
        named(
          event.selected_model
            ? `${humanizeModel(event.selected_model)} won the backtest.`
            : "The dashboard now reflects this run.",
        ),
      );
      return;
    }

    if (event.stage === "cancelled") {
      ui.settleTracked("run", id, "cancelled");
      toast.info(
        "Forecast cancelled",
        named("No more model work will be started for this run."),
      );
      return;
    }

    ui.settleTracked("run", id, "failed");
    toast.action(
      "error",
      "Forecast failed",
      { label: "Show details", onClick: () => useUiStore.getState().openTracked("run", id) },
      named(event.error ?? "The run did not finish."),
    );
  }

  const newestRunId = tracked.filter((item) => item.kind === "run").at(-1)?.id ?? null;
  useTabTitleProgress(useWatchedRun(liveRunId ?? newestRunId).progress);

  return (
    <>
      {tracked.map((item) =>
        item.kind === "run" ? (
          <RunWatcher
            key={`run:${item.id}`}
            id={item.id}
            live={item.id === liveRunId}
            onSettled={announce}
          />
        ) : (
          <BatchWatcher key={`batch:${item.id}`} id={item.id} />
        ),
      )}
      {children}
    </>
  );
}

function useTabTitleProgress(progress: ForecastProgress): void {
  const original = useRef<string | null>(null);

  useEffect(() => {
    if (typeof document === "undefined") return;
    original.current ??= document.title;
    const base = original.current;

    const paint = () => {
      if (progress.status === "idle") {
        document.title = base;
        return;
      }
      if (!document.hidden) {
        document.title = base;
        return;
      }
      if (progress.status === "completed") document.title = `✓ Forecast ready — ${base}`;
      else if (progress.status === "failed") document.title = `⚠ Forecast failed — ${base}`;
      else if (progress.queueAhead !== null) document.title = `⏳ Queued — ${base}`;
      else document.title = `(${Math.round(progress.progress * 100)}%) ${base}`;
    };

    paint();
    document.addEventListener("visibilitychange", paint);
    return () => {
      document.removeEventListener("visibilitychange", paint);
      document.title = base;
    };
  }, [progress.status, progress.progress, progress.queueAhead]);
}
