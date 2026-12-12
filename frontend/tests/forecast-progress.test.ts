import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  RUN_STAGES,
  STAGE_LABELS,
  stagesFor,
  useElapsed,
  useForecastProgress,
} from "@/hooks/use-forecast-progress";
import type { ForecastProgressEvent } from "@/types/api";

const RUN_ID = "11111111-2222-3333-4444-555555555555";

const opened: FakeEventSource[] = [];

class FakeEventSource {
  onmessage: ((event: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  onopen: (() => void) | null = null;
  closed = false;

  private readonly listeners = new Map<string, Array<() => void>>();

  constructor(readonly url: string) {
    opened.push(this);
  }

  addEventListener(name: string, handler: () => void) {
    this.listeners.set(name, [...(this.listeners.get(name) ?? []), handler]);
  }

  removeEventListener(name: string, handler: () => void) {
    this.listeners.set(name, (this.listeners.get(name) ?? []).filter((one) => one !== handler));
  }

  dispatch(name: string) {
    act(() => this.listeners.get(name)?.forEach((handler) => handler()));
  }

  close() {
    this.closed = true;
  }

  open() {
    act(() => this.onopen?.());
  }

  emit(event: Partial<ForecastProgressEvent>) {
    const payload: ForecastProgressEvent = {
      run_id: RUN_ID,
      status: "running",
      progress: 0.3,
      stage: "backtesting",
      message: null,
      selected_model: null,
      error: null,
      ...event,
    };
    act(() => this.onmessage?.({ data: JSON.stringify(payload) }));
  }

  fail() {
    act(() => this.onerror?.());
  }
}

const getForecastRun = vi.fn();

const getForecastProgress = vi.fn();

vi.mock("@/lib/supabase", () => ({
  authConfigured: false,
  accessToken: () => Promise.resolve(null),
}));

vi.mock("@/lib/api", () => ({
  forecastEventsUrl: (id: string, token?: string | null) =>
    `http://api.test/api/forecasts/${id}/events${token ? `?access_token=${token}` : ""}`,
  getForecastRun: (id: string) => getForecastRun(id),
  getForecastProgress: (id: string) => getForecastProgress(id),
}));

beforeEach(() => {
  opened.length = 0;
  getForecastRun.mockReset();
  getForecastProgress.mockReset();

  getForecastProgress.mockRejectedValue(new Error("nothing to recover"));
  vi.stubGlobal("EventSource", FakeEventSource);
  vi.useFakeTimers({ shouldAdvanceTime: true });
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("following a forecast", () => {
  it("opens nothing until there is a run to watch", () => {
    const { result } = renderHook(() => useForecastProgress(null));

    expect(opened).toHaveLength(0);
    expect(result.current.status).toBe("idle");
  });

  it("reports each stage as it arrives", () => {
    const { result } = renderHook(() => useForecastProgress(RUN_ID));

    expect(opened).toHaveLength(1);
    opened[0]!.open();
    opened[0]!.emit({ status: "running", progress: 0.3, stage: "backtesting" });

    expect(result.current.stage).toBe("backtesting");
    expect(result.current.progress).toBe(0.3);
    expect(result.current.isStreaming).toBe(true);
    expect(result.current.isReconnecting).toBe(false);
  });

  it("announces completion once and closes the stream", () => {
    const onComplete = vi.fn();
    renderHook(() => useForecastProgress(RUN_ID, onComplete));

    opened[0]!.emit({ status: "completed", progress: 1, stage: "complete" });

    expect(onComplete).toHaveBeenCalledTimes(1);
    expect(onComplete.mock.calls[0]![0].status).toBe("completed");
    expect(opened[0]!.closed).toBe(true);
  });

  it("reconnects when the stream drops mid-run", async () => {
    const { result } = renderHook(() => useForecastProgress(RUN_ID));

    opened[0]!.open();
    opened[0]!.emit({ status: "running", progress: 0.3, stage: "backtesting" });
    opened[0]!.fail();

    expect(result.current.isReconnecting).toBe(true);

    expect(result.current.stage).toBe("backtesting");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1_100);
    });

    expect(opened.length).toBeGreaterThan(1);

    opened[1]!.open();
    opened[1]!.emit({ status: "running", progress: 0.75, stage: "fitting" });

    expect(result.current.isReconnecting).toBe(false);
    expect(result.current.progress).toBe(0.75);
  });

  it("falls back to polling when the stream cannot be re-established", async () => {
    getForecastProgress.mockResolvedValue({
      run_id: RUN_ID,
      status: "completed",
      progress: 1,
      stage: "complete",
      message: null,
      selected_model: "theta",
      error: null,
    });

    const onComplete = vi.fn();
    renderHook(() => useForecastProgress(RUN_ID, onComplete));

    for (let attempt = 0; attempt < 6; attempt += 1) {
      const source = opened[opened.length - 1]!;
      source.fail();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(9_000);
      });
    }

    await waitFor(() => expect(getForecastProgress).toHaveBeenCalledWith(RUN_ID));
    await waitFor(() => expect(onComplete).toHaveBeenCalledTimes(1));
    expect(onComplete.mock.calls[0]![0].selected_model).toBe("theta");
  });

  it("tries the live stream again while it is polling, and stops polling once it is back", async () => {
    getForecastProgress.mockResolvedValue({
      run_id: RUN_ID,
      status: "running",
      progress: 0.4,
      stage: "backtesting",
      message: null,
      selected_model: null,
      error: null,
    });

    const { result } = renderHook(() => useForecastProgress(RUN_ID));

    for (let attempt = 0; attempt < 4; attempt += 1) {
      opened[opened.length - 1]!.fail();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(9_000);
      });
    }

    expect(result.current.isPolling).toBe(true);
    const beforeResume = opened.length;

    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });

    expect(opened.length).toBe(beforeResume + 1);
    opened[opened.length - 1]!.open();

    expect(result.current.isStreaming).toBe(true);
    expect(result.current.isPolling).toBe(false);

    const callsWhenBack = getForecastProgress.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(getForecastProgress.mock.calls.length).toBe(callsWhenBack);
  });

  it("never calls back twice, even if a late frame arrives", () => {
    const onComplete = vi.fn();
    renderHook(() => useForecastProgress(RUN_ID, onComplete));

    opened[0]!.emit({ status: "completed", stage: "complete", progress: 1 });
    opened[0]!.emit({ status: "completed", stage: "complete", progress: 1 });

    expect(onComplete).toHaveBeenCalledTimes(1);
  });

  it("ignores a truncated frame instead of tearing the stream down", () => {
    const { result } = renderHook(() => useForecastProgress(RUN_ID));

    opened[0]!.emit({ status: "running", progress: 0.5, stage: "fitting" });
    act(() => opened[0]!.onmessage?.({ data: "{not json" }));

    expect(result.current.stage).toBe("fitting");
    expect(opened[0]!.closed).toBe(false);
  });

  it("uses the newest callback rather than the one from the first render", () => {
    const first = vi.fn();
    const second = vi.fn();

    const { rerender } = renderHook(
      ({ callback }) => useForecastProgress(RUN_ID, callback),
      { initialProps: { callback: first } },
    );

    rerender({ callback: second });
    opened[0]!.emit({ status: "completed", stage: "complete", progress: 1 });

    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledTimes(1);
    expect(opened).toHaveLength(1);
  });

  it("treats the server ending a long-held stream as a reconnect, not a failure", async () => {
    const { result } = renderHook(() => useForecastProgress(RUN_ID));

    opened[0]!.open();
    opened[0]!.emit({ status: "running", progress: 0.4, stage: "fitting" });
    opened[0]!.dispatch("expired");

    expect(opened[0]!.closed).toBe(true);
    expect(opened.length).toBe(2);
    expect(result.current.isPolling).toBe(false);
  });

  it("does not spend its stream attempts on a connection the browser knows it lacks", async () => {
    const { result } = renderHook(() => useForecastProgress(RUN_ID));

    opened[0]!.open();
    vi.stubGlobal("navigator", { onLine: false });
    opened[0]!.fail();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2_000);
    });

    expect(opened.length).toBe(1);
    expect(result.current.isPolling).toBe(true);
  });

  it("goes back to the stream the moment the connection returns", async () => {
    renderHook(() => useForecastProgress(RUN_ID));

    opened[0]!.open();
    vi.stubGlobal("navigator", { onLine: false });
    opened[0]!.fail();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2_000);
    });

    vi.stubGlobal("navigator", { onLine: true });
    await act(async () => {
      window.dispatchEvent(new Event("online"));
      await vi.advanceTimersByTimeAsync(10);
    });

    expect(opened.length).toBe(2);
  });

  it("reports a run that is queued rather than one that is 22% done", () => {
    const { result } = renderHook(() => useForecastProgress(RUN_ID));

    opened[0]!.open();
    opened[0]!.emit({
      status: "running",
      progress: 0.22,
      stage: "waiting",
      message: "Waiting for one of 2 model workers to come free — 2 pieces of work ahead.",
      queue_ahead: 2,
    });

    expect(result.current.queueAhead).toBe(2);
    expect(result.current.hasQueued).toBe(true);
  });

  it("stops reporting a queue the moment the run has a worker", () => {
    const { result } = renderHook(() => useForecastProgress(RUN_ID));

    opened[0]!.open();
    opened[0]!.emit({ status: "running", progress: 0.22, stage: "waiting", queue_ahead: 1 });
    opened[0]!.emit({ status: "running", progress: 0.3, stage: "backtesting" });

    expect(result.current.queueAhead).toBeNull();
    expect(result.current.hasQueued).toBe(true);
  });

  it("treats being next in line as queued, not as not-queued", () => {
    const { result } = renderHook(() => useForecastProgress(RUN_ID));

    opened[0]!.open();
    opened[0]!.emit({ status: "running", progress: 0.22, stage: "waiting", queue_ahead: 0 });

    expect(result.current.queueAhead).toBe(0);
  });

  it("sees a position change as news, not as a duplicate frame", () => {
    const { result } = renderHook(() => useForecastProgress(RUN_ID));

    opened[0]!.open();
    opened[0]!.emit({ status: "running", progress: 0.22, stage: "waiting", queue_ahead: 3 });
    opened[0]!.emit({ status: "running", progress: 0.22, stage: "waiting", queue_ahead: 1 });

    expect(result.current.queueAhead).toBe(1);
  });

  it("closes the stream when the watcher goes away", () => {
    const { unmount } = renderHook(() => useForecastProgress(RUN_ID));

    unmount();

    expect(opened[0]!.closed).toBe(true);
  });
});

describe("the steps a run is shown as having", () => {
  it("leaves the grain steps out of a run that has no grain", () => {
    expect(stagesFor(false)).toEqual(RUN_STAGES);
    expect(stagesFor(false)).not.toContain("fitting_series");
  });

  it("adds the grain steps after the total is stored", () => {
    const stages = stagesFor(true);

    expect(stages.slice(-2)).toEqual(["fitting_series", "storing_series"]);
    expect(stages.indexOf("fitting_series")).toBeGreaterThan(stages.indexOf("persisting"));
  });

  it("names every step it lists", () => {
    for (const stage of stagesFor(true)) {
      expect(STAGE_LABELS[stage], stage).toBeTruthy();
    }
  });

  it("leaves the wait out of a run that never waited for a worker", () => {
    expect(stagesFor(false)).not.toContain("waiting");
  });

  it("shows the wait for a run that queued, in front of the search it was waiting on", () => {
    const stages = stagesFor(false, true);

    expect(stages.indexOf("waiting")).toBe(stages.indexOf("aggregating") + 1);
    expect(stages.indexOf("waiting")).toBeLessThan(stages.indexOf("backtesting"));
  });

  it("keeps the grain steps last when a grouped run also queued", () => {
    const stages = stagesFor(true, true);

    expect(stages).toContain("waiting");
    expect(stages.at(-1)).toBe("storing_series");
  });

  it("matches the order the backend reports them in", () => {
    expect(stagesFor(true)).toEqual([
      "aggregating",
      "backtesting",
      "fitting",
      "building_outputs",
      "persisting",
      "generating_insights",
      "fitting_series",
      "storing_series",
    ]);
  });
});

describe("how long a run has been going", () => {
  it("shows nothing before a run starts", () => {
    const { result } = renderHook(() => useElapsed(null, false));

    expect(result.current).toBeNull();
  });

  it("counts up while the run is going", async () => {
    const started = Date.now();
    const { result } = renderHook(() => useElapsed(started, true));

    expect(result.current).toBe("0:00");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(65_000);
    });

    expect(result.current).toBe("1:05");
  });

  it("stops at the total rather than blanking when the run ends", async () => {
    const started = Date.now();
    const { rerender, result } = renderHook(
      ({ running }) => useElapsed(started, running),
      { initialProps: { running: true } },
    );

    await act(async () => {
      await vi.advanceTimersByTimeAsync(42_000);
    });
    expect(result.current).toBe("0:42");

    rerender({ running: false });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });

    expect(result.current).toBe("0:42");
  });

  it("reports the run's own age, not the age of the panel watching it", async () => {
    const startedTwoMinutesAgo = Date.now() - 125_000;
    const { result } = renderHook(() => useElapsed(startedTwoMinutesAgo, true));

    expect(result.current).toBe("2:05");
  });
});
