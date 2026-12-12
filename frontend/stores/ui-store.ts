"use client";

import { create } from "zustand";
import { useShallow } from "zustand/react/shallow";

import type { ForecastView, Insight } from "@/types/api";

export type ModalKind =
  | "none"
  | "add-connector"
  | "edit-connector"
  | "upload-dataset"
  | "configure-forecast"
  | "connector-import"
  | "model-detail"
  | "all-insights"
  | "settings";

export type MobileRail = "navigation" | "insights" | null;

const WORKSPACE_STORAGE_KEY = "forecast_hub_workspace";

interface StoredWorkspace {
  view: ForecastView;
  rangeStart: string | null;
  rangeEnd: string | null;
  runId: string | null;
}

const DEFAULT_WORKSPACE: StoredWorkspace = {
  view: "base",
  rangeStart: null,
  rangeEnd: null,
  runId: null,
};

function storedDate(value: unknown): string | null {
  return typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value) ? value : null;
}

function storedRunId(value: unknown): string | null {
  return typeof value === "string" &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(value)
    ? value
    : null;
}

function readWorkspace(): StoredWorkspace | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.sessionStorage.getItem(WORKSPACE_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<StoredWorkspace>;
    const rangeStart = storedDate(parsed.rangeStart);
    const rangeEnd = storedDate(parsed.rangeEnd);
    const reversed = Boolean(rangeStart && rangeEnd && rangeStart > rangeEnd);
    return {
      view: parsed.view === "best" || parsed.view === "worst" ? parsed.view : "base",
      rangeStart: reversed ? null : rangeStart,
      rangeEnd: reversed ? null : rangeEnd,
      runId: storedRunId(parsed.runId),
    };
  } catch {
    return null;
  }
}

function writeWorkspace(workspace: StoredWorkspace): void {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.setItem(WORKSPACE_STORAGE_KEY, JSON.stringify(workspace));
  } catch {
  }
}

const TRACKED_STORAGE_KEY = "forecast_hub_tracked_forecasts";
const SINGLE_RUN_STORAGE_KEY = "forecast_hub_active_run";
const MAX_TRACKED = 12;

export type TrackedKind = "run" | "batch";
export type TrackedOutcome = "completed" | "failed" | "cancelled";

export interface TrackedRef {
  kind: TrackedKind;
  id: string;
}

export interface TrackedForecast extends TrackedRef {
  name: string | null;
  trackedAt: number;
  outcome: TrackedOutcome | null;
}

function sameForecast(a: TrackedRef, b: TrackedRef): boolean {
  return a.kind === b.kind && a.id === b.id;
}

function storedTime(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : Date.now();
}

function capped(tracked: TrackedForecast[]): TrackedForecast[] {
  const kept = [...tracked];
  while (kept.length > MAX_TRACKED) {
    const finished = kept.findIndex((item) => item.outcome !== null);
    kept.splice(finished === -1 ? 0 : finished, 1);
  }
  return kept;
}

function readTracked(): TrackedForecast[] {
  if (typeof window === "undefined") return [];
  const found: TrackedForecast[] = [];
  const keep = (kind: unknown, rawId: unknown, name: unknown, trackedAt: unknown) => {
    const id = storedRunId(rawId);
    if (!id || (kind !== "run" && kind !== "batch")) return;
    if (found.some((item) => sameForecast(item, { kind, id }))) return;
    found.push({
      kind,
      id,
      name: typeof name === "string" ? name : null,
      trackedAt: storedTime(trackedAt),
      outcome: null,
    });
  };

  try {
    const parsed: unknown = JSON.parse(window.sessionStorage.getItem(TRACKED_STORAGE_KEY) ?? "[]");
    if (Array.isArray(parsed)) {
      for (const entry of parsed as (Partial<TrackedForecast> | null)[]) {
        keep(entry?.kind, entry?.id, entry?.name, entry?.trackedAt);
      }
    }
  } catch {
  }

  try {
    const single = window.sessionStorage.getItem(SINGLE_RUN_STORAGE_KEY);
    if (single) {
      window.sessionStorage.removeItem(SINGLE_RUN_STORAGE_KEY);
      const parsed = JSON.parse(single) as { id?: unknown; startedAt?: unknown } | null;
      keep("run", parsed?.id, null, parsed?.startedAt);
    }
  } catch {
  }

  return capped(found);
}

function writeTracked(tracked: TrackedForecast[]): void {
  if (typeof window === "undefined") return;
  try {
    const unfinished = tracked
      .filter((item) => item.outcome === null)
      .map(({ kind, id, name, trackedAt }) => ({ kind, id, name, trackedAt }));
    if (unfinished.length > 0) {
      window.sessionStorage.setItem(TRACKED_STORAGE_KEY, JSON.stringify(unfinished));
    } else {
      window.sessionStorage.removeItem(TRACKED_STORAGE_KEY);
    }
  } catch {
  }
}

function liveRunId(tracked: TrackedForecast[], detail: TrackedRef | null): string | null {
  const unfinished = tracked.filter((item) => item.kind === "run" && item.outcome === null);
  if (detail?.kind === "run" && unfinished.some((item) => item.id === detail.id)) return detail.id;
  return unfinished.at(-1)?.id ?? null;
}

interface UiState {
  commandOpen: boolean;
  setCommandOpen: (open: boolean) => void;
  view: ForecastView;
  rangeStart: string | null;
  rangeEnd: string | null;
  runId: string | null;

  modal: ModalKind;

  modalTargetId: string | null;
  insightDrawer: Insight | null;
  mobileRail: MobileRail;

  tracked: TrackedForecast[];

  trackedDetail: TrackedRef | null;

  activeRunId: string | null;

  setView: (view: ForecastView) => void;
  setRange: (start: string | null, end: string | null) => void;
  setRunId: (runId: string | null) => void;

  openModal: (modal: ModalKind, targetId?: string | null) => void;
  closeModal: () => void;

  openInsight: (insight: Insight) => void;
  closeInsight: () => void;

  openRail: (rail: Exclude<MobileRail, null>) => void;
  closeRail: () => void;

  track: (forecast: TrackedRef & { name?: string | null }) => void;
  stopTracking: (kind: TrackedKind, id: string) => void;
  settleTracked: (kind: TrackedKind, id: string, outcome: TrackedOutcome) => void;
  resumeTracked: (kind: TrackedKind, id: string) => void;
  openTracked: (kind: TrackedKind, id: string) => void;
  showRunForm: () => void;
  setActiveRun: (runId: string | null) => void;
  hydrateWorkspace: () => void;
  resetDashboardFilters: () => void;
}

export const useUiStore = create<UiState>((set, get) => ({
  commandOpen: false,
  setCommandOpen: (commandOpen) => set({ commandOpen }),
  ...DEFAULT_WORKSPACE,

  modal: "none",
  modalTargetId: null,
  insightDrawer: null,
  mobileRail: null,
  tracked: [],
  trackedDetail: null,
  activeRunId: null,

  setView: (view) => {
    const state = get();
    if (state.view === view) return;
    writeWorkspace({
      view,
      rangeStart: state.rangeStart,
      rangeEnd: state.rangeEnd,
      runId: state.runId,
    });
    set({ view });
  },
  setRange: (rangeStart, rangeEnd) => {
    if (rangeStart && rangeEnd && rangeStart > rangeEnd) return;
    const state = get();
    if (state.rangeStart === rangeStart && state.rangeEnd === rangeEnd) return;
    writeWorkspace({ view: state.view, rangeStart, rangeEnd, runId: state.runId });
    set({ rangeStart, rangeEnd });
  },
  setRunId: (runId) => {
    const state = get();
    if (state.runId === runId) return;
    writeWorkspace({
      view: state.view,
      rangeStart: state.rangeStart,
      rangeEnd: state.rangeEnd,
      runId,
    });
    set({ runId });
  },

  openModal: (modal, modalTargetId = null) =>
    set({
      modal,
      modalTargetId,
      mobileRail: null,
      insightDrawer: null,
      ...withoutDetail(get().tracked),
    }),
  closeModal: () => {
    const state = get();
    if (state.modal === "none" && state.modalTargetId === null && state.trackedDetail === null) {
      return;
    }
    set({ modal: "none", modalTargetId: null, ...withoutDetail(state.tracked) });
  },

  openInsight: (insightDrawer) =>
    set({
      insightDrawer,
      mobileRail: null,
      modal: "none",
      modalTargetId: null,
      ...withoutDetail(get().tracked),
    }),
  closeInsight: () => {
    if (get().insightDrawer === null) return;
    set({ insightDrawer: null });
  },

  openRail: (mobileRail) =>
    set({
      mobileRail,
      modal: "none",
      modalTargetId: null,
      insightDrawer: null,
      ...withoutDetail(get().tracked),
    }),
  closeRail: () => {
    if (get().mobileRail === null) return;
    set({ mobileRail: null });
  },

  track: ({ kind, id, name = null }) => {
    const { tracked } = get();
    const known = tracked.find((item) => sameForecast(item, { kind, id }));
    if (known) {
      if (name === null || known.name === name) return;
      followTracked(tracked.map((item) => (item === known ? { ...item, name } : item)));
      return;
    }
    followTracked(capped([...tracked, { kind, id, name, trackedAt: Date.now(), outcome: null }]));
  },

  stopTracking: (kind, id) => {
    const { tracked } = get();
    const kept = tracked.filter((item) => !sameForecast(item, { kind, id }));
    if (kept.length !== tracked.length) followTracked(kept);
  },

  settleTracked: (kind, id, outcome) => {
    const { tracked } = get();
    const known = tracked.find((item) => sameForecast(item, { kind, id }));
    if (!known || known.outcome === outcome) return;
    followTracked(tracked.map((item) => (item === known ? { ...item, outcome } : item)));
  },

  resumeTracked: (kind, id) => {
    const { tracked } = get();
    const known = tracked.find((item) => sameForecast(item, { kind, id }));
    if (!known || known.outcome === null) return;
    followTracked(tracked.map((item) => (item === known ? { ...item, outcome: null } : item)));
  },

  openTracked: (kind, id) => {
    const { tracked } = get();
    if (!tracked.some((item) => sameForecast(item, { kind, id }))) return;
    const trackedDetail = { kind, id };
    set({
      modal: "configure-forecast",
      modalTargetId: null,
      mobileRail: null,
      insightDrawer: null,
      trackedDetail,
      activeRunId: liveRunId(tracked, trackedDetail),
    });
  },

  showRunForm: () => {
    const state = get();
    if (state.trackedDetail === null) return;
    set(withoutDetail(state.tracked));
  },

  setActiveRun: (runId) => {
    if (runId) {
      get().track({ kind: "run", id: runId });
      return;
    }
    const current = get().activeRunId;
    if (current) get().stopTracking("run", current);
  },

  hydrateWorkspace: () => {
    if (get().tracked.length === 0) {
      const tracked = readTracked();
      if (tracked.length > 0) followTracked(tracked);
    }

    const stored = readWorkspace();
    if (!stored) return;
    const state = get();
    if (
      state.view === stored.view &&
      state.rangeStart === stored.rangeStart &&
      state.rangeEnd === stored.rangeEnd &&
      state.runId === stored.runId
    ) return;
    set(stored);
  },

  resetDashboardFilters: () => {
    const state = get();
    if (
      state.view === DEFAULT_WORKSPACE.view &&
      state.rangeStart === null &&
      state.rangeEnd === null &&
      state.runId === null
    ) return;
    writeWorkspace(DEFAULT_WORKSPACE);
    set(DEFAULT_WORKSPACE);
  },
}));

function withoutDetail(tracked: TrackedForecast[]) {
  return { trackedDetail: null, activeRunId: liveRunId(tracked, null) };
}

function followTracked(tracked: TrackedForecast[]): void {
  const wanted = useUiStore.getState().trackedDetail;
  const trackedDetail =
    wanted && tracked.some((item) => sameForecast(item, wanted)) ? wanted : null;
  writeTracked(tracked);
  useUiStore.setState({ tracked, trackedDetail, activeRunId: liveRunId(tracked, trackedDetail) });
}

export function useDashboardFilters() {
  return useUiStore(
    useShallow((state) => ({
      view: state.view,
      start: state.rangeStart,
      end: state.rangeEnd,
      runId: state.runId,
    })),
  );
}

export function useHasDashboardFilters() {
  return useUiStore((state) => Boolean(
    state.runId || state.rangeStart || state.rangeEnd || state.view !== DEFAULT_WORKSPACE.view,
  ));
}
