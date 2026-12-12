import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ForecastActivity } from "@/components/dashboard/forecast-activity";
import {
  ForecastRunProvider,
  useForecastActivity,
} from "@/components/dashboard/forecast-run-watcher";
import { IDLE_PROGRESS, type ForecastProgress } from "@/hooks/use-forecast-progress";
import { useToastStore } from "@/stores/toast-store";
import { useUiStore } from "@/stores/ui-store";
import type { ForecastBatch, ForecastProgressEvent, ForecastRun } from "@/types/api";

const RUN_A = "11111111-2222-4333-8444-555555555555";
const RUN_B = "22222222-3333-4444-8555-666666666666";
const RUN_C = "33333333-4444-4555-8666-777777777777";
const RUN_D = "55555555-6666-4777-8888-999999999999";
const BATCH = "44444444-5555-4666-8777-888888888888";

const hooks = vi.hoisted(() => ({
  pathname: "/reports",
  push: vi.fn(),
  progress: vi.fn(),
  runs: {} as Record<string, unknown>,
  batches: {} as Record<string, unknown>,
  lostBatches: [] as string[],
  refetch: vi.fn(),
  refresh: vi.fn(),
  cancel: vi.fn(),
  retryRun: vi.fn(),
  retryBatch: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => hooks.pathname,
  useRouter: () => ({ push: hooks.push }),
}));

vi.mock("@/lib/supabase", () => ({
  authConfigured: false,
  accessToken: () => Promise.resolve(null),
}));

vi.mock("@/lib/api", () => ({
  ApiError: class extends Error {},
  forecastEventsUrl: (id: string) => `http://api.test/api/forecasts/${id}/events`,
  getForecastProgress: (id: string) => hooks.progress(id),
}));

vi.mock("@/hooks/use-dashboard", () => ({
  useForecastRun: (id: string) => ({ data: hooks.runs[id], refetch: hooks.refetch }),
  useForecastBatch: (id: string) => ({
    data: hooks.batches[id],
    isError: hooks.lostBatches.includes(id),
  }),
  useRetryForecastBatch: () => ({ mutate: hooks.retryBatch, isPending: false }),
  useRetryForecastRun: () => ({ mutate: hooks.retryRun, isPending: false }),
  useCancelForecastRun: () => ({ mutate: hooks.cancel, isPending: false }),
  useRefreshDashboard: () => hooks.refresh,
}));

const streams: FakeEventSource[] = [];

class FakeEventSource {
  onmessage: ((event: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  onopen: (() => void) | null = null;
  closed = false;

  constructor(readonly url: string) {
    streams.push(this);
  }

  addEventListener() {}

  close() {
    this.closed = true;
  }

  emit(event: ForecastProgressEvent) {
    act(() => this.onmessage?.({ data: JSON.stringify(event) }));
  }
}

function frame(runId: string, changes: Partial<ForecastProgressEvent> = {}): ForecastProgressEvent {
  return {
    run_id: runId,
    status: "running",
    progress: 0.4,
    stage: "backtesting",
    message: null,
    selected_model: null,
    error: null,
    updated_at: "2026-01-01T00:00:10Z",
    ...changes,
  };
}

function run(id: string, changes: Partial<ForecastRun> = {}): ForecastRun {
  return {
    id,
    name: "Sales forecast",
    status: "running",
    group_by: [],
    started_at: null,
    completed_at: null,
    created_at: new Date().toISOString(),
    selected_model: null,
    error_message: null,
    ...changes,
  } as ForecastRun;
}

function batch(
  state: ForecastBatch["state"],
  counts: ForecastBatch["counts"],
  measures: ForecastBatch["measures"] = [],
): ForecastBatch {
  return {
    id: BATCH,
    dataset_id: "d1",
    name: "Sales batch",
    created_at: new Date().toISOString(),
    measures,
    counts,
    state,
  };
}

function watching(progress: Partial<ForecastProgress>, meta?: ForecastRun) {
  return { progress: { ...IDLE_PROGRESS, status: "running" as const, ...progress }, run: meta };
}

const ui = () => useUiStore.getState();
const liveStreams = () => streams.filter((stream) => !stream.closed);
const toasts = () => useToastStore.getState().toasts;

async function pass(milliseconds: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(milliseconds);
  });
}

function openTray() {
  fireEvent.click(screen.getByRole("button", { name: /^Tracked forecasts?:/ }));
}

function row(name: string): HTMLElement {
  return screen.getByText(name).closest("li") as HTMLElement;
}

beforeEach(() => {
  streams.length = 0;
  window.sessionStorage.clear();
  hooks.pathname = "/reports";
  hooks.runs = {};
  hooks.batches = {};
  hooks.lostBatches = [];
  for (const spy of [
    hooks.push,
    hooks.progress,
    hooks.refetch,
    hooks.refresh,
    hooks.cancel,
    hooks.retryRun,
    hooks.retryBatch,
  ]) {
    spy.mockReset();
  }
  hooks.progress.mockImplementation((id: string) => Promise.resolve(frame(id)));
  useUiStore.setState({
    tracked: [],
    trackedDetail: null,
    activeRunId: null,
    modal: "none",
    modalTargetId: null,
    runId: null,
  });
  useForecastActivity.setState({ runs: {}, batches: {} });
  useToastStore.getState().clear();
  vi.stubGlobal("EventSource", FakeEventSource);
  vi.useFakeTimers({ shouldAdvanceTime: true });
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("watching several forecasts at once", () => {
  it("opens one live stream however many runs are watched, and polls the rest", async () => {
    for (const id of [RUN_A, RUN_B, RUN_C, RUN_D]) ui().track({ kind: "run", id });
    ui().track({ kind: "batch", id: BATCH });

    render(<ForecastRunProvider>{null}</ForecastRunProvider>);
    await pass(0);

    expect(liveStreams()).toHaveLength(1);
    expect(liveStreams()[0]!.url).toContain(RUN_D);
    for (const id of [RUN_A, RUN_B, RUN_C]) expect(hooks.progress).toHaveBeenCalledWith(id);

    await pass(20_000);

    expect(streams).toHaveLength(1);
    expect(useForecastActivity.getState().runs[RUN_A]?.progress.stage).toBe("backtesting");
  });

  it("moves the one stream to the run whose details are opened", async () => {
    for (const id of [RUN_A, RUN_B, RUN_C]) ui().track({ kind: "run", id });
    render(<ForecastRunProvider>{null}</ForecastRunProvider>);
    await pass(0);

    act(() => ui().openTracked("run", RUN_A));
    await pass(0);

    expect(liveStreams()).toHaveLength(1);
    expect(liveStreams()[0]!.url).toContain(RUN_A);

    act(() => ui().closeModal());
    await pass(0);

    expect(liveStreams()).toHaveLength(1);
    expect(liveStreams()[0]!.url).toContain(RUN_C);
  });

  it("says so when any watched run finishes, streamed or polled", async () => {
    ui().track({ kind: "run", id: RUN_A, name: "Units forecast" });
    ui().track({ kind: "run", id: RUN_B, name: "Sales forecast" });
    hooks.progress.mockImplementation((id: string) =>
      Promise.resolve(
        id === RUN_A
          ? frame(id, { status: "completed", progress: 1, stage: "complete", selected_model: "theta" })
          : frame(id),
      ),
    );

    render(<ForecastRunProvider>{null}</ForecastRunProvider>);
    await pass(0);

    expect(toasts().map((toast) => [toast.title, toast.description])).toEqual([
      ["Forecast complete", "Units forecast · Theta won the backtest."],
    ]);
    expect(ui().tracked.find((item) => item.id === RUN_A)?.outcome).toBe("completed");

    liveStreams()[0]!.emit(
      frame(RUN_B, {
        status: "failed",
        progress: 0.5,
        stage: "failed",
        error: "No history.",
        updated_at: "2026-01-01T00:00:20Z",
      }),
    );

    expect(toasts().at(-1)).toMatchObject({
      tone: "error",
      title: "Forecast failed",
      description: "Sales forecast · No history.",
    });
    expect(ui().tracked.find((item) => item.id === RUN_B)?.outcome).toBe("failed");
    expect(window.sessionStorage.getItem("forecast_hub_tracked_forecasts")).toBeNull();
  });

  it("reports a cancelled run as cancelled, not as a failure", async () => {
    ui().track({ kind: "run", id: RUN_A });
    render(<ForecastRunProvider>{null}</ForecastRunProvider>);
    await pass(0);

    liveStreams()[0]!.emit(
      frame(RUN_A, { status: "failed", stage: "cancelled", updated_at: "2026-01-01T00:00:20Z" }),
    );

    expect(toasts().at(-1)).toMatchObject({ tone: "info", title: "Forecast cancelled" });
    expect(ui().tracked[0]?.outcome).toBe("cancelled");
  });

  it("opens the failed run's own details from its toast", async () => {
    ui().track({ kind: "run", id: RUN_A });
    ui().track({ kind: "run", id: RUN_B });
    hooks.progress.mockImplementation((id: string) =>
      Promise.resolve(id === RUN_A ? frame(id, { status: "failed", stage: "failed" }) : frame(id)),
    );
    render(<ForecastRunProvider>{null}</ForecastRunProvider>);
    await pass(0);

    act(() => toasts().at(-1)!.action!.onClick());

    expect(ui().modal).toBe("configure-forecast");
    expect(ui().trackedDetail).toEqual({ kind: "run", id: RUN_A });
  });

  it("does not repeat a toast when the page that watches is mounted again", async () => {
    ui().track({ kind: "run", id: RUN_A });
    hooks.progress.mockImplementation((id: string) =>
      Promise.resolve(frame(id, { status: "completed", progress: 1, stage: "complete" })),
    );

    const first = render(<ForecastRunProvider>{null}</ForecastRunProvider>);
    await pass(0);
    first.unmount();
    render(<ForecastRunProvider>{null}</ForecastRunProvider>);
    await pass(0);

    expect(toasts()).toHaveLength(1);
    expect(useForecastActivity.getState().runs[RUN_A]?.progress.status).toBe("completed");
  });
});

describe("watching a batch", () => {
  const all = (completed: number, failed: number, active: number) => ({
    all: 3,
    completed,
    failed,
    active,
  });

  it("says how many finished once every measure is done", async () => {
    ui().track({ kind: "batch", id: BATCH });
    hooks.batches[BATCH] = batch("running", all(1, 0, 2));
    const view = render(<ForecastRunProvider>{null}</ForecastRunProvider>);
    await pass(0);
    expect(toasts()).toEqual([]);

    hooks.batches[BATCH] = batch("completed", all(3, 0, 0));
    view.rerender(<ForecastRunProvider>{null}</ForecastRunProvider>);

    expect(toasts().at(-1)).toMatchObject({
      tone: "success",
      title: "Sales batch",
      description: "3 of 3 finished",
    });
    expect(ui().tracked[0]?.outcome).toBe("completed");
  });

  it("offers to retry the failed measures, and watches the batch again when they are retried", async () => {
    ui().track({ kind: "batch", id: BATCH, name: "Sales batch" });
    hooks.batches[BATCH] = batch("partial", all(2, 1, 0));
    const view = render(<ForecastRunProvider>{null}</ForecastRunProvider>);
    await pass(0);

    const told = toasts().at(-1)!;
    expect(told).toMatchObject({ tone: "error", description: "2 finished · 1 failed" });
    expect(told.action?.label).toBe("Retry failed");

    act(() => told.action!.onClick());
    expect(hooks.retryBatch).toHaveBeenCalledWith(BATCH);

    hooks.batches[BATCH] = batch("running", all(2, 0, 1));
    view.rerender(<ForecastRunProvider>{null}</ForecastRunProvider>);
    expect(ui().tracked[0]?.outcome).toBeNull();

    hooks.batches[BATCH] = batch("completed", all(3, 0, 0));
    view.rerender(<ForecastRunProvider>{null}</ForecastRunProvider>);

    expect(toasts().at(-1)).toMatchObject({ tone: "success", description: "3 of 3 finished" });
  });
});

describe("the activity tray", () => {
  function show() {
    render(<ForecastActivity placement="corner" />);
    openTray();
  }

  it("is not there when nothing is being watched", () => {
    render(<ForecastActivity placement="corner" />);

    expect(screen.queryByRole("button")).toBeNull();
  });

  it("sums up what is being watched before it is opened", () => {
    ui().track({ kind: "run", id: RUN_A });
    ui().track({ kind: "run", id: RUN_B });
    ui().track({ kind: "run", id: RUN_C });
    ui().track({ kind: "batch", id: BATCH });
    ui().settleTracked("run", RUN_B, "failed");
    ui().settleTracked("run", RUN_C, "cancelled");
    ui().settleTracked("batch", BATCH, "completed");

    render(<ForecastActivity placement="corner" />);

    expect(
      screen.getByText("Forecasts · 1 in progress · 1 failed · 1 finished · 1 cancelled"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("list")).toBeNull();
  });

  it("names each run and says what it is doing, how far along and for how long", () => {
    ui().track({ kind: "run", id: RUN_A, name: "Sales forecast" });
    ui().track({ kind: "run", id: RUN_B, name: "Units forecast" });
    ui().track({ kind: "run", id: RUN_C, name: "Price forecast" });
    const tenMinutesAgo = new Date(Date.now() - 600_000).toISOString();
    useForecastActivity.setState({
      runs: {
        [RUN_A]: watching(
          { progress: 0.42, stage: "backtesting" },
          run(RUN_A, { name: "Sales forecast", started_at: tenMinutesAgo }),
        ),
        [RUN_B]: watching({ stage: "waiting", progress: 0.22, queueAhead: 2 }),
        [RUN_C]: watching({ stage: "waiting", progress: 0.22, queueAhead: 0 }),
      },
      batches: {},
    });

    show();

    const sales = within(row("Sales forecast"));
    expect(sales.getByText("42%")).toBeInTheDocument();
    expect(sales.getByText("Backtesting candidate models")).toBeInTheDocument();
    expect(sales.getByText("10:00")).toBeInTheDocument();
    expect(sales.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "42");

    expect(within(row("Units forecast")).getByText("Queued · 2 ahead")).toBeInTheDocument();
    expect(within(row("Units forecast")).queryByText("22%")).toBeNull();
    expect(within(row("Units forecast")).queryByRole("progressbar")).toBeNull();
    expect(within(row("Price forecast")).getByText("Queued · next in line")).toBeInTheDocument();
  });

  it("times a run from its own start, not from when it began to be watched", async () => {
    ui().track({ kind: "run", id: RUN_A, name: "Sales forecast" });
    useForecastActivity.setState({
      runs: {
        [RUN_A]: watching(
          { stage: "fitting" },
          run(RUN_A, {
            created_at: new Date(Date.now() - 900_000).toISOString(),
            started_at: new Date(Date.now() - 605_000).toISOString(),
          }),
        ),
      },
      batches: {},
    });

    show();
    expect(within(row("Sales forecast")).getByText("10:05")).toBeInTheDocument();

    await pass(5_000);
    expect(within(row("Sales forecast")).getByText("10:10")).toBeInTheDocument();
  });

  it("shows a cancelled run as cancelled in a neutral tone", () => {
    ui().track({ kind: "run", id: RUN_A, name: "Sales forecast" });
    ui().track({ kind: "run", id: RUN_B, name: "Units forecast" });
    useForecastActivity.setState({
      runs: {
        [RUN_A]: watching({ status: "failed", stage: "cancelled" }),
        [RUN_B]: watching({ status: "failed", stage: "failed", error: "No history." }),
      },
      batches: {},
    });

    show();

    const cancelled = within(row("Sales forecast")).getByText("Cancelled");
    expect(cancelled.className).toContain("bg-surface-muted");
    expect(cancelled.className).not.toContain("negative");
    expect(within(row("Sales forecast")).queryByText("Failed")).toBeNull();

    expect(within(row("Units forecast")).getByText("Failed").className).toContain("negative");
    expect(within(row("Units forecast")).getByText("No history.")).toBeInTheDocument();
  });

  it("asks before cancelling a run, and cancels that run", () => {
    ui().track({ kind: "run", id: RUN_A, name: "Sales forecast" });
    ui().track({ kind: "run", id: RUN_B, name: "Units forecast" });
    useForecastActivity.setState({
      runs: { [RUN_A]: watching({ stage: "fitting" }), [RUN_B]: watching({ stage: "fitting" }) },
      batches: {},
    });
    show();

    fireEvent.click(within(row("Units forecast")).getByRole("button", { name: "Cancel" }));
    expect(hooks.cancel).not.toHaveBeenCalled();
    expect(within(row("Units forecast")).getByText("Cancel this forecast?")).toBeInTheDocument();

    fireEvent.click(within(row("Units forecast")).getByRole("button", { name: "Keep running" }));
    expect(hooks.cancel).not.toHaveBeenCalled();

    fireEvent.click(within(row("Units forecast")).getByRole("button", { name: "Cancel" }));
    fireEvent.click(within(row("Units forecast")).getByRole("button", { name: "Yes, cancel it" }));
    expect(hooks.cancel).toHaveBeenCalledWith(RUN_B);
  });

  it("retries a failed run with the same settings and watches the new run instead", () => {
    ui().track({ kind: "run", id: RUN_A, name: "Sales forecast" });
    useForecastActivity.setState({
      runs: { [RUN_A]: watching({ status: "failed", stage: "failed" }) },
      batches: {},
    });
    hooks.retryRun.mockImplementation(
      (_id: string, options: { onSuccess: (next: ForecastRun) => void }) =>
        options.onSuccess(run(RUN_B, { name: "Sales forecast (retry)" })),
    );
    show();

    fireEvent.click(within(row("Sales forecast")).getByRole("button", { name: "Retry" }));

    expect(hooks.retryRun.mock.calls[0]![0]).toBe(RUN_A);
    expect(ui().tracked.map((item) => item.id)).toEqual([RUN_B]);
    expect(screen.getByText("Sales forecast (retry)")).toBeInTheDocument();
  });

  it("offers no retry for a run that is still going", () => {
    ui().track({ kind: "run", id: RUN_A, name: "Sales forecast" });
    useForecastActivity.setState({ runs: { [RUN_A]: watching({ stage: "fitting" }) }, batches: {} });
    show();

    expect(within(row("Sales forecast")).queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("can always stop watching, whatever state the forecast is in", () => {
    ui().track({ kind: "run", id: RUN_A, name: "Running" });
    ui().track({ kind: "run", id: RUN_B, name: "Done" });
    ui().track({ kind: "run", id: RUN_C, name: "Broken" });
    ui().track({ kind: "run", id: RUN_D, name: "Gone" });
    ui().track({ kind: "batch", id: BATCH, name: "Sales batch" });
    useForecastActivity.setState({
      runs: {
        [RUN_A]: watching({ stage: "fitting" }),
        [RUN_B]: watching({ status: "completed", stage: "complete", progress: 1 }),
        [RUN_C]: watching({ status: "failed", stage: "failed" }),
        [RUN_D]: watching({ stage: "fitting", isLost: true }),
      },
      batches: {},
    });
    show();

    for (const name of ["Running", "Done", "Broken", "Gone", "Sales batch"]) {
      expect(within(row(name)).getByRole("button", { name: "Stop watching" })).toBeInTheDocument();
    }

    fireEvent.click(within(row("Broken")).getByRole("button", { name: "Stop watching" }));

    expect(ui().tracked.map((item) => item.id)).toEqual([RUN_A, RUN_B, RUN_D, BATCH]);
    expect(screen.queryByText("Broken")).toBeNull();
  });

  it("opens a forecast's details from its row", () => {
    ui().track({ kind: "run", id: RUN_A, name: "Sales forecast" });
    ui().track({ kind: "batch", id: BATCH, name: "Sales batch" });
    useForecastActivity.setState({
      runs: { [RUN_A]: watching({ stage: "fitting" }) },
      batches: {
        [BATCH]: {
          batch: batch("running", { all: 2, completed: 1, failed: 0, active: 1 }),
          lost: false,
          heardAt: Date.now(),
        },
      },
    });
    render(<ForecastActivity placement="dialog" />);
    openTray();

    fireEvent.click(within(row("Sales batch")).getByRole("button", { name: "Details" }));

    expect(ui().modal).toBe("configure-forecast");
    expect(ui().trackedDetail).toEqual({ kind: "batch", id: BATCH });
  });

  it("takes a finished run to the dashboard and stops watching it", () => {
    ui().track({ kind: "run", id: RUN_A, name: "Sales forecast" });
    useForecastActivity.setState({
      runs: {
        [RUN_A]: watching(
          { status: "completed", stage: "complete", progress: 1 },
          run(RUN_A, { selected_model: "theta" }),
        ),
      },
      batches: {},
    });
    show();

    expect(within(row("Sales forecast")).getByText("Theta won the backtest")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "View forecast" }));

    expect(ui().runId).toBe(RUN_A);
    expect(ui().tracked).toEqual([]);
    expect(hooks.push).toHaveBeenCalledWith("/dashboard");
  });

  it("steps aside for the dialog's own copy while a dialog is open", () => {
    ui().track({ kind: "run", id: RUN_A });
    render(
      <>
        <div data-testid="corner">
          <ForecastActivity placement="corner" />
        </div>
        <div data-testid="dialog">
          <ForecastActivity placement="dialog" />
        </div>
      </>,
    );
    expect(within(screen.getByTestId("corner")).getByRole("button")).toBeInTheDocument();

    act(() => ui().openModal("upload-dataset"));

    expect(within(screen.getByTestId("corner")).queryByRole("button")).toBeNull();
    fireEvent.click(within(screen.getByTestId("dialog")).getByRole("button"));
    expect(screen.queryByRole("button", { name: "Details" })).toBeNull();
    expect(screen.getByRole("button", { name: "Stop watching" })).toBeInTheDocument();
  });
});

describe("a watched forecast that has gone quiet or missing", () => {
  it("says a running forecast is slow after a minute without an update", async () => {
    ui().track({ kind: "run", id: RUN_A, name: "Sales forecast" });
    useForecastActivity.setState({
      runs: { [RUN_A]: watching({ stage: "fitting", heardAt: Date.now() }) },
      batches: {},
    });
    render(<ForecastActivity placement="corner" />);
    openTray();

    await pass(59_000);
    expect(within(row("Sales forecast")).getByText("Fitting the selected model")).toBeInTheDocument();

    await pass(2_000);
    expect(
      within(row("Sales forecast")).getByText(
        "No update for a minute — still working, slower than usual",
      ),
    ).toBeInTheDocument();
    expect(within(row("Sales forecast")).getByRole("button", { name: "Cancel" })).toBeInTheDocument();

    act(() =>
      useForecastActivity.setState({
        runs: { [RUN_A]: watching({ stage: "fitting", heardAt: Date.now() }) },
        batches: {},
      }),
    );
    expect(within(row("Sales forecast")).getByText("Fitting the selected model")).toBeInTheDocument();
  });

  it("does not call a queued forecast slow", async () => {
    ui().track({ kind: "run", id: RUN_A, name: "Sales forecast" });
    useForecastActivity.setState({
      runs: { [RUN_A]: watching({ stage: "waiting", queueAhead: 3, heardAt: Date.now() }) },
      batches: {},
    });
    render(<ForecastActivity placement="corner" />);
    openTray();

    await pass(180_000);

    expect(within(row("Sales forecast")).getByText("Queued · 3 ahead")).toBeInTheDocument();
    expect(screen.queryByText(/No update for a minute/)).toBeNull();
  });

  it("says it lost track of a run, and offers to stop watching or look in Reports", () => {
    ui().track({ kind: "run", id: RUN_A, name: "Sales forecast" });
    useForecastActivity.setState({
      runs: { [RUN_A]: watching({ stage: "fitting", isLost: true }) },
      batches: {},
    });
    render(<ForecastActivity placement="corner" />);

    expect(screen.getByText("Forecasts · 1 lost")).toBeInTheDocument();
    openTray();

    const lost = within(row("Sales forecast"));
    expect(lost.getByText("Lost track of this run")).toBeInTheDocument();
    expect(lost.queryByRole("progressbar")).toBeNull();
    expect(lost.queryByRole("button", { name: "Cancel" })).toBeNull();
    expect(lost.getByRole("button", { name: "Stop watching" })).toBeInTheDocument();

    fireEvent.click(lost.getByRole("button", { name: "Open in Reports" }));
    expect(hooks.push).toHaveBeenCalledWith("/reports");
  });

  it("stops asking about a run the server no longer knows", async () => {
    ui().track({ kind: "run", id: RUN_A, name: "Sales forecast" });
    hooks.progress.mockRejectedValue(Object.assign(new Error("Not found"), { status: 404 }));

    render(
      <ForecastRunProvider>
        <ForecastActivity placement="corner" />
      </ForecastRunProvider>,
    );
    await pass(0);
    openTray();

    expect(within(row("Sales forecast")).getByText("Lost track of this run")).toBeInTheDocument();
    const asked = hooks.progress.mock.calls.length;

    await pass(120_000);

    expect(hooks.progress.mock.calls.length).toBe(asked);
    expect(liveStreams()).toHaveLength(0);
  });

  it("says it lost track of a batch it cannot read", async () => {
    ui().track({ kind: "batch", id: BATCH, name: "Sales batch" });
    hooks.lostBatches = [BATCH];

    render(
      <ForecastRunProvider>
        <ForecastActivity placement="corner" />
      </ForecastRunProvider>,
    );
    await pass(0);
    openTray();

    expect(within(row("Sales batch")).getByText("Lost track of these forecasts")).toBeInTheDocument();
    expect(within(row("Sales batch")).getByRole("button", { name: "Stop watching" })).toBeInTheDocument();
  });
});

describe("a batch in the tray", () => {
  it("counts its measures and keeps the retry for the ones that failed", () => {
    ui().track({ kind: "batch", id: BATCH, name: "Sales batch" });
    ui().settleTracked("batch", BATCH, "failed");
    useForecastActivity.setState({
      runs: {},
      batches: {
        [BATCH]: {
          batch: batch("partial", { all: 3, completed: 2, failed: 1, active: 0 }),
          lost: false,
          heardAt: null,
        },
      },
    });
    render(<ForecastActivity placement="corner" />);
    openTray();

    const sales = within(row("Sales batch"));
    expect(sales.getByText("1 failed")).toBeInTheDocument();
    expect(sales.getByText("2 of 3 finished · 1 failed")).toBeInTheDocument();

    fireEvent.click(sales.getByRole("button", { name: "Retry failed" }));
    expect(hooks.retryBatch).toHaveBeenCalledWith(BATCH);
  });

  it("cancels every measure still going, after asking", () => {
    ui().track({ kind: "batch", id: BATCH, name: "Sales batch" });
    const measure = (target: string, changes: Partial<ForecastRun> | null) => ({
      target_column: target,
      aggregation: null,
      unit: null,
      attempts: 1,
      run: changes ? run(`${target}-run`, changes) : null,
    });
    useForecastActivity.setState({
      runs: {},
      batches: {
        [BATCH]: {
          batch: batch("running", { all: 3, completed: 1, failed: 0, active: 2 }, [
            measure("sales", { status: "completed", stage: "complete" }),
            measure("units", { status: "running", stage: "fitting" }),
            measure("price", { status: "pending", stage: "queued" }),
          ]),
          lost: false,
          heardAt: Date.now(),
        },
      },
    });
    render(<ForecastActivity placement="corner" />);
    openTray();

    const sales = within(row("Sales batch"));
    expect(sales.getByText("1 of 3")).toBeInTheDocument();
    fireEvent.click(sales.getByRole("button", { name: "Cancel" }));
    fireEvent.click(sales.getByRole("button", { name: "Yes, cancel it" }));

    expect(hooks.cancel.mock.calls.map((call) => call[0])).toEqual(["units-run", "price-run"]);
  });
});
