import { beforeEach, describe, expect, it } from "vitest";

import { useUiStore } from "@/stores/ui-store";

const RUN_A = "11111111-2222-4333-8444-555555555555";
const RUN_B = "22222222-3333-4444-8555-666666666666";
const RUN_C = "33333333-4444-4555-8666-777777777777";
const BATCH = "44444444-5555-4666-8777-888888888888";

const ui = () => useUiStore.getState();

function reload() {
  useUiStore.setState({
    tracked: [],
    trackedDetail: null,
    activeRunId: null,
    modal: "none",
    modalTargetId: null,
  });
  ui().hydrateWorkspace();
}

function watched() {
  return ui().tracked.map((item) => `${item.kind}:${item.id}`);
}

beforeEach(() => {
  window.sessionStorage.clear();
  useUiStore.setState({
    tracked: [],
    trackedDetail: null,
    activeRunId: null,
    modal: "none",
    modalTargetId: null,
  });
});

describe("the forecasts being watched", () => {
  it("keeps several runs and a batch through closing the dialog and reloading the page", () => {
    ui().track({ kind: "run", id: RUN_A, name: "Sales" });
    ui().track({ kind: "batch", id: BATCH, name: "Sales batch" });
    ui().track({ kind: "run", id: RUN_B, name: "Units" });
    ui().openTracked("batch", BATCH);
    ui().closeModal();

    expect(watched()).toEqual([`run:${RUN_A}`, `batch:${BATCH}`, `run:${RUN_B}`]);

    reload();

    expect(watched()).toEqual([`run:${RUN_A}`, `batch:${BATCH}`, `run:${RUN_B}`]);
    expect(ui().tracked.map((item) => item.name)).toEqual(["Sales", "Sales batch", "Units"]);
  });

  it("watches a forecast once, however many times it is asked to", () => {
    ui().track({ kind: "run", id: RUN_A });
    ui().track({ kind: "run", id: RUN_A, name: "Sales" });
    ui().track({ kind: "run", id: RUN_A });

    expect(watched()).toEqual([`run:${RUN_A}`]);
    expect(ui().tracked[0]?.name).toBe("Sales");
  });

  it("carries over the one run an older version of the page was watching", () => {
    window.sessionStorage.setItem(
      "forecast_hub_active_run",
      JSON.stringify({ id: RUN_A, startedAt: 1_700_000_000_000 }),
    );

    reload();

    expect(ui().tracked).toEqual([
      { kind: "run", id: RUN_A, name: null, trackedAt: 1_700_000_000_000, outcome: null },
    ]);
    expect(window.sessionStorage.getItem("forecast_hub_active_run")).toBeNull();

    reload();
    expect(watched()).toEqual([`run:${RUN_A}`]);
  });

  it("drops stored entries that are not forecasts", () => {
    window.sessionStorage.setItem(
      "forecast_hub_tracked_forecasts",
      JSON.stringify([
        { kind: "run", id: "not-an-id" },
        { kind: "plan", id: RUN_A },
        null,
        { kind: "run", id: RUN_B, name: 7, trackedAt: "yesterday" },
      ]),
    );

    reload();

    expect(watched()).toEqual([`run:${RUN_B}`]);
    expect(ui().tracked[0]?.name).toBeNull();
  });

  it("survives storage that is not JSON", () => {
    window.sessionStorage.setItem("forecast_hub_tracked_forecasts", "{nope");

    reload();

    expect(ui().tracked).toEqual([]);
  });

  it("keeps a finished forecast listed until the page reloads", () => {
    ui().track({ kind: "run", id: RUN_A });
    ui().track({ kind: "run", id: RUN_B });
    ui().settleTracked("run", RUN_A, "completed");

    expect(ui().tracked.find((item) => item.id === RUN_A)?.outcome).toBe("completed");

    reload();

    expect(watched()).toEqual([`run:${RUN_B}`]);
  });

  it("watches a batch again once its failed measures are retried", () => {
    ui().track({ kind: "batch", id: BATCH });
    ui().settleTracked("batch", BATCH, "failed");
    ui().resumeTracked("batch", BATCH);

    reload();

    expect(watched()).toEqual([`batch:${BATCH}`]);
  });

  it("stops watching one forecast without touching the others", () => {
    ui().track({ kind: "run", id: RUN_A });
    ui().track({ kind: "batch", id: BATCH });
    ui().stopTracking("run", RUN_A);

    expect(watched()).toEqual([`batch:${BATCH}`]);

    reload();
    expect(watched()).toEqual([`batch:${BATCH}`]);
  });

  it("lets go of the oldest finished forecast when the list is full", () => {
    ui().track({ kind: "run", id: RUN_A });
    ui().track({ kind: "run", id: RUN_B });
    ui().settleTracked("run", RUN_B, "completed");
    for (let extra = 0; extra < 11; extra += 1) {
      ui().track({ kind: "run", id: `00000000-0000-4000-8000-0000000000${String(extra).padStart(2, "0")}` });
    }

    expect(ui().tracked).toHaveLength(12);
    expect(watched()).toContain(`run:${RUN_A}`);
    expect(watched()).not.toContain(`run:${RUN_B}`);
  });
});

describe("the one run followed live", () => {
  it("is the newest unfinished run", () => {
    ui().track({ kind: "run", id: RUN_A });
    ui().track({ kind: "batch", id: BATCH });
    ui().track({ kind: "run", id: RUN_B });

    expect(ui().activeRunId).toBe(RUN_B);

    ui().settleTracked("run", RUN_B, "failed");
    expect(ui().activeRunId).toBe(RUN_A);

    ui().settleTracked("run", RUN_A, "completed");
    expect(ui().activeRunId).toBeNull();
  });

  it("is the run whose details are open, and goes back to the newest when they close", () => {
    ui().track({ kind: "run", id: RUN_A });
    ui().track({ kind: "run", id: RUN_B });
    ui().track({ kind: "run", id: RUN_C });

    ui().openTracked("run", RUN_A);
    expect(ui().activeRunId).toBe(RUN_A);
    expect(ui().modal).toBe("configure-forecast");

    ui().closeModal();
    expect(ui().activeRunId).toBe(RUN_C);
  });

  it("still answers to the single-run calls older code makes", () => {
    ui().setActiveRun(RUN_A);
    expect(ui().activeRunId).toBe(RUN_A);
    expect(watched()).toEqual([`run:${RUN_A}`]);

    ui().setActiveRun(null);
    expect(ui().activeRunId).toBeNull();
    expect(ui().tracked).toEqual([]);
  });
});

describe("opening the forecast dialog", () => {
  it("shows the form for a new forecast while another is still running", () => {
    ui().track({ kind: "run", id: RUN_A });
    ui().openTracked("run", RUN_A);
    ui().closeModal();

    ui().openModal("configure-forecast");

    expect(ui().trackedDetail).toBeNull();
    expect(watched()).toEqual([`run:${RUN_A}`]);
  });

  it("shows a watched forecast's progress only when that forecast is asked for", () => {
    ui().track({ kind: "batch", id: BATCH });

    ui().openTracked("batch", BATCH);
    expect(ui().trackedDetail).toEqual({ kind: "batch", id: BATCH });

    ui().showRunForm();
    expect(ui().trackedDetail).toBeNull();
    expect(ui().modal).toBe("configure-forecast");
  });

  it("does not open progress for a forecast nobody is watching", () => {
    ui().openTracked("run", RUN_A);

    expect(ui().modal).toBe("none");
    expect(ui().trackedDetail).toBeNull();
  });

  it("goes back to the form when the forecast on show stops being watched", () => {
    ui().track({ kind: "run", id: RUN_A });
    ui().openTracked("run", RUN_A);
    ui().stopTracking("run", RUN_A);

    expect(ui().trackedDetail).toBeNull();
  });
});
