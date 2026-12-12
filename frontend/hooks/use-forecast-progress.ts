"use client";

import { useEffect, useRef, useState } from "react";

import { accessToken, authConfigured } from "@/lib/supabase";
import { forecastEventsUrl, getForecastProgress } from "@/lib/api";
import type { ForecastProgressEvent } from "@/types/api";

export interface ForecastProgress {
  status: ForecastProgressEvent["status"] | "idle";
  progress: number;
  stage: string;
  message: string | null;
  error: string | null;

  queueAhead: number | null;

  hasQueued: boolean;

  isStreaming: boolean;

  isReconnecting: boolean;

  isPolling: boolean;

  lastUpdatedAt: number | null;
}

const IDLE: ForecastProgress = {
  status: "idle",
  progress: 0,
  stage: "",
  message: null,
  error: null,
  queueAhead: null,
  hasQueued: false,
  isStreaming: false,
  isReconnecting: false,
  isPolling: false,
  lastUpdatedAt: null,
};

const MAX_STREAM_ATTEMPTS = 3;
const RECONNECT_BASE_MS = 1_000;
const RECONNECT_CEILING_MS = 8_000;
const POLL_INTERVAL_MS = 2_000;
const STREAM_RESUME_MS = 30_000;

function offline(): boolean {
  return typeof navigator !== "undefined" && navigator.onLine === false;
}

type Transport = "connecting" | "streaming" | "retrying" | "polling";

function isTerminal(status: ForecastProgressEvent["status"]): boolean {
  return status === "completed" || status === "failed";
}

export function useForecastProgress(
  runId: string | null,
  onComplete?: (event: ForecastProgressEvent) => void,
): ForecastProgress {
  const [state, setState] = useState<ForecastProgress>(IDLE);

  const onCompleteRef = useRef(onComplete);
  onCompleteRef.current = onComplete;

  useEffect(() => {
    if (!runId) {
      setState(IDLE);
      return;
    }

    const id = runId;
    setState({ ...IDLE, status: "pending", stage: "queued" });

    let done = false;
    let attempts = 0;
    let queued = false;
    let newestFrame = 0;
    let newestSignature = "";
    let currentTransport: Transport = "connecting";
    let pollInFlight = false;
    let source: EventSource | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let pollTimer: ReturnType<typeof setInterval> | null = null;
    let resumeTimer: ReturnType<typeof setTimeout> | null = null;
    const controller = new AbortController();

    function teardown() {
      controller.abort();
      source?.close();
      source = null;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      if (pollTimer) clearInterval(pollTimer);
      if (resumeTimer) clearTimeout(resumeTimer);
      reconnectTimer = null;
      pollTimer = null;
      resumeTimer = null;
    }

    function settle(event: ForecastProgressEvent) {
      if (done) return;
      done = true;
      teardown();
      onCompleteRef.current?.(event);
    }

    function apply(
      event: ForecastProgressEvent,
      transport: Transport,
    ): boolean {
      if (done) return false;
      const signature =
        event.updated_at ??
        [
          event.status,
          event.progress,
          event.stage,
          event.message,
          event.error,
          event.queue_ahead,
        ].join(":");
      if (signature === newestSignature) return false;
      const parsed = event.updated_at
        ? Date.parse(event.updated_at)
        : Number.NaN;
      const frameTime = Number.isNaN(parsed) ? Date.now() : parsed;

      if (frameTime < newestFrame && !isTerminal(event.status)) return false;
      newestFrame = frameTime;
      newestSignature = signature;

      const waiting = event.stage === "waiting";
      if (waiting) queued = true;

      setState({
        status: event.status,
        progress: event.progress,
        stage: event.stage,
        message: event.message,
        error: event.error,
        queueAhead: waiting ? (event.queue_ahead ?? 0) : null,
        hasQueued: queued,
        isStreaming: !isTerminal(event.status) && transport === "streaming",
        isReconnecting: !isTerminal(event.status) && transport === "retrying",
        isPolling: !isTerminal(event.status) && transport === "polling",
        lastUpdatedAt: frameTime,
      });
      if (isTerminal(event.status)) settle(event);
      return true;
    }

    function scheduleStreamResume() {
      if (resumeTimer || done) return;
      resumeTimer = setTimeout(() => {
        resumeTimer = null;
        if (done) return;
        attempts = MAX_STREAM_ATTEMPTS;
        connect();
      }, STREAM_RESUME_MS);
    }

    function stopPolling() {
      if (!pollTimer) return;
      clearInterval(pollTimer);
      pollTimer = null;
    }

    function startPolling() {
      scheduleStreamResume();
      if (pollTimer || done) return;

      currentTransport = "polling";
      setState((previous) => ({
        ...previous,
        isStreaming: false,
        isReconnecting: false,
        isPolling: true,
      }));

      const check = async () => {
        if (done || pollInFlight) return;
        pollInFlight = true;
        try {
          apply(await getForecastProgress(id, controller.signal), "polling");
        } catch {
        } finally {
          pollInFlight = false;
        }
      };

      void check();
      pollTimer = setInterval(() => void check(), POLL_INTERVAL_MS);
    }

    function connect() {
      reconnectTimer = null;
      if (done) return;

      if (offline()) {
        startPolling();
        return;
      }

      if (!authConfigured) {
        openStream(forecastEventsUrl(id));
        return;
      }

      void accessToken().then((token) => {
        if (done) return;
        openStream(forecastEventsUrl(id, token));
      });
    }

    function openStream(url: string) {
      source?.close();
      source = new EventSource(url);
      const openedSource = source;

      source.onopen = () => {
        if (done || source !== openedSource) return;
        attempts = 0;
        currentTransport = "streaming";
        stopPolling();
        setState((previous) => ({
          ...previous,
          isStreaming: true,
          isReconnecting: false,
          isPolling: false,
        }));
      };

      openedSource.addEventListener?.("expired", () => {
        openedSource.close();
        if (done || source !== openedSource) return;
        attempts = 0;
        source = null;
        connect();
      });

      source.onmessage = (message) => {
        if (done || source !== openedSource) return;
        try {
          const event = JSON.parse(message.data) as ForecastProgressEvent;
          if (apply(event, "streaming")) {
            attempts = 0;
            currentTransport = "streaming";
          }
        } catch {}
      };

      source.onerror = () => {
        openedSource.close();
        if (source !== openedSource) return;
        source = null;
        if (done || reconnectTimer) return;

        attempts += 1;
        if (attempts > MAX_STREAM_ATTEMPTS) {
          startPolling();
          return;
        }

        currentTransport = "retrying";
        setState((previous) => ({
          ...previous,
          isStreaming: false,
          isReconnecting: true,
        }));
        const window = Math.min(
          RECONNECT_BASE_MS * 2 ** (attempts - 1),
          RECONNECT_CEILING_MS,
        );
        reconnectTimer = setTimeout(
          connect,
          window / 2 + Math.random() * (window / 2),
        );
      };
    }

    function onOnline() {
      if (done) return;
      attempts = 0;
      stopPolling();
      if (resumeTimer) {
        clearTimeout(resumeTimer);
        resumeTimer = null;
      }
      if (reconnectTimer) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
      source?.close();
      source = null;
      connect();
    }

    void Promise.resolve(getForecastProgress(id, controller.signal))
      .then((event) => {
        if (event && newestFrame === 0) apply(event, currentTransport);
      })
      .catch(() => undefined);
    connect();
    window.addEventListener("online", onOnline);
    return () => {
      done = true;
      window.removeEventListener("online", onOnline);
      teardown();
    };
  }, [runId]);

  return state;
}

export const RUN_STAGES = [
  "aggregating",
  "backtesting",
  "fitting",
  "building_outputs",
  "persisting",
  "generating_insights",
];

export const GRAIN_STAGES = ["fitting_series", "storing_series"];

export function stagesFor(grouped: boolean, queued = false): string[] {
  const core = queued
    ? ["aggregating", "waiting", ...RUN_STAGES.slice(1)]
    : RUN_STAGES;
  return grouped ? [...core, ...GRAIN_STAGES] : core;
}

export function useElapsed(
  startedAt: number | null,
  running: boolean,
): string | null {
  const [seconds, setSeconds] = useState<number | null>(null);

  useEffect(() => {
    if (startedAt === null) {
      setSeconds(null);
      return;
    }
    const read = () =>
      setSeconds(Math.max(0, Math.floor((Date.now() - startedAt) / 1000)));
    read();
    if (!running) return;
    const tick = setInterval(read, 1000);
    return () => clearInterval(tick);
  }, [startedAt, running]);

  if (seconds === null) return null;
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

export const STAGE_LABELS: Record<string, string> = {
  queued: "Queued",
  requeued: "Queued again after an interruption",
  aggregating: "Aggregating series",
  waiting: "Waiting for a model worker",
  backtesting: "Backtesting candidate models",
  fitting: "Fitting the selected model",
  building_outputs: "Building forecast outputs",
  fitting_series: "Forecasting grouped series",
  persisting: "Storing results",
  generating_insights: "Generating insights",
  storing_series: "Storing grouped results",
  complete: "Complete",
  failed: "Failed",
  interrupted: "Interrupted",
  cancelled: "Cancelled",
};
