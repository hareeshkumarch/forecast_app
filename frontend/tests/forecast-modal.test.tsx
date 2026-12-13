import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useContext } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ForecastModal } from "@/components/dashboard/forecast-modal";
import { useForecastActivity } from "@/components/dashboard/forecast-run-watcher";
import { FieldContext } from "@/components/ui/primitives";
import type { SelectOption } from "@/components/ui/select";
import { IDLE_PROGRESS, type ForecastProgress } from "@/hooks/use-forecast-progress";
import { useConfirmStore } from "@/stores/confirm-store";
import { useUiStore } from "@/stores/ui-store";
import type {
  DatasetColumn,
  DatasetDetail,
  ForecastBatch,
  ModelKind,
  RunDefaults,
} from "@/types/api";

const hooks = vi.hoisted(() => ({
  models: [
    "naive",
    "seasonal_naive",
    "holt_winters",
    "ets",
    "theta",
    "croston",
    "sarimax",
    "prophet",
    "gradient_boosting",
    "ensemble",
  ] as ModelKind[],
  dataset: null as DatasetDetail | null,
  capabilities: null as unknown,
  quality: { blocked: false, issues: [], grouping: null } as unknown,
  start: vi.fn(),
  batch: vi.fn(),
  plan: vi.fn(),
  retryBatch: vi.fn(),
  retryRun: vi.fn(),
  cancel: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard",
  useRouter: () => ({ push: vi.fn() }),
}));

vi.mock("@/components/ui/select", () => ({
  Select: function NativeSelect({
    value,
    onChange,
    options,
    label,
  }: {
    value: string;
    onChange: (value: string) => void;
    options: SelectOption[];
    label?: string;
  }) {
    const field = useContext(FieldContext);
    return (
      <select
        id={field?.controlId}
        aria-label={label}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      >
        <option value="" />
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    );
  },
}));

vi.mock("@/components/dashboard/data-quality-panel", () => ({ DataQualityPanel: () => null }));
vi.mock("@/components/dashboard/batch-progress", () => ({ BatchProgress: () => null }));

vi.mock("@/hooks/use-dashboard", () => {
  const mutation = (mutate: unknown) => ({ mutate, reset: vi.fn(), isPending: false });
  const quality = {
    get data() {
      return hooks.quality;
    },
    isLoading: false,
    error: null,
  };
  return {
    PICKER_LIMIT: 200,
    useDatasets: () => ({
      data: { rows: hooks.dataset ? [hooks.dataset] : [] },
    }),
    useDataset: (id: string | null) => ({ data: id ? hooks.dataset : undefined }),
    useDatasetProfile: (id: string | null) => ({
      data: id ? { dataset_id: id, max_series: 200 } : undefined,
    }),
    useDatasetDrivers: () => ({ data: [] }),
    useDatasetQuality: () => quality,
    useCapabilities: () => ({ data: hooks.capabilities }),
    useStartForecast: () => mutation(hooks.start),
    useStartForecastBatch: () => mutation(hooks.batch),
    useCreateForecastPlan: () => mutation(hooks.plan),
    useRetryForecastBatch: () => mutation(hooks.retryBatch),
    useRetryForecastRun: () => mutation(hooks.retryRun),
    useCancelForecastRun: () => mutation(hooks.cancel),
    useForecastBatch: () => ({ data: undefined, isError: false }),
    useForecastRun: () => ({ data: undefined, refetch: vi.fn() }),
    useRefreshDashboard: () => vi.fn(),
  };
});

function column(name: string, kind: DatasetColumn["kind"], role: DatasetColumn["role"], distinct = 0) {
  return {
    id: name,
    name,
    position: 0,
    kind,
    role,
    dtype: kind,
    null_count: 0,
    distinct_count: distinct,
    min_value: null,
    max_value: null,
    mean_value: null,
    sample_values: [],
    is_date_candidate: kind === "date",
    is_target_candidate: kind === "numeric",
  } satisfies DatasetColumn;
}

function dataset(runDefaults: RunDefaults | null = null): DatasetDetail {
  return {
    id: "d1",
    name: "Sales",
    original_filename: "sales.csv",
    source_kind: "upload",
    connector_id: null,
    status: "ready",
    file_size_bytes: 1,
    row_count: 100,
    column_count: 8,
    missing_value_count: 0,
    date_range_start: null,
    date_range_end: null,
    time_column: "week",
    target_column: "sales",
    frequency: "weekly",
    horizon: 8,
    error_message: null,
    run_defaults: runDefaults,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    columns: [
      column("week", "date", "time"),
      column("sales", "numeric", "target"),
      column("units", "numeric", "measure"),
      column("price", "numeric", "measure"),
      column("volume", "numeric", "weight"),
      column("region", "categorical", "dimension", 3),
      column("product", "categorical", "dimension", 4),
      column("store", "categorical", "dimension", 5),
    ],
    intake: {},
  };
}

const FAST: ModelKind[] = ["naive", "seasonal_naive", "ets", "theta", "croston"];

const NO_LLM = {
  llm_provider: null,
  llm_api_key: null,
  llm_model: null,
  llm_base_url: null,
  llm_input_cost_per_million: null,
  llm_output_cost_per_million: null,
};

const DEFAULT_RUN = {
  dataset_id: "d1",
  name: "Sales forecast",
  frequency: "weekly",
  horizon: 8,
  confidence_level: 0.8,
  region_column: "region",
  category_column: "product",
  group_by: [],
  weight_column: "volume",
  gap_fill: "auto",
  outlier_treatment: "none",
  max_folds: 3,
  max_series: undefined,
  metric_weights: undefined,
  gbm_max_depth: undefined,
  gbm_learning_rate: undefined,
  candidate_models: FAST,
  driver_columns: undefined,
  known_future_drivers: undefined,
  availability_driver: undefined,
  prophet_changepoint_prior_scale: undefined,
  outlier_mad_threshold: undefined,
  complexity_penalty_scale: undefined,
  ...NO_LLM,
  target_column: "sales",
  aggregation: "sum",
};

async function openDialog(runDefaults: RunDefaults | null = null, missing: ModelKind[] = []) {
  hooks.dataset = dataset(runDefaults);
  hooks.capabilities = {
    models: hooks.models.map((model) => ({
      model,
      label: model,
      available: !missing.includes(model),
      reason: missing.includes(model) ? "Not installed on this server" : null,
    })),
    unavailable_models: [],
  };
  act(() => useUiStore.getState().openModal("configure-forecast"));
  render(<ForecastModal />);
  await waitFor(() => expect(labelled("Run name")).toHaveValue("Sales forecast"));
}

function labelled(label: string) {
  return screen.getByLabelText(new RegExp(`^${label}\\*?$`));
}

function fill(label: string, value: string) {
  fireEvent.change(labelled(label), { target: { value } });
}

function tick(label: string) {
  fireEvent.click(screen.getByRole("checkbox", { name: new RegExp(`^${label}\\b`) }));
}

function press(name: string | RegExp) {
  fireEvent.click(screen.getByRole("button", { name }));
}

function lastCall(spy: ReturnType<typeof vi.fn>) {
  expect(spy).toHaveBeenCalledOnce();
  return spy.mock.calls[0]![0];
}

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  hooks.quality = { blocked: false, issues: [], grouping: null };
  for (const spy of [
    hooks.start,
    hooks.batch,
    hooks.plan,
    hooks.retryBatch,
    hooks.retryRun,
    hooks.cancel,
  ]) {
    spy.mockReset();
  }
  act(() => {
    useConfirmStore.getState().resolve(false);
    useUiStore.getState().closeModal();
    useUiStore.setState({ tracked: [], trackedDetail: null, activeRunId: null });
    useForecastActivity.setState({ runs: {}, batches: {} });
  });
});

describe("the run dialog", () => {
  it("seeds itself from the dataset and starts one run with its settings", async () => {
    await openDialog();

    expect(labelled("Measure")).toHaveValue("sales");
    expect(labelled("Time step")).toHaveValue("weekly");
    expect(labelled("How far ahead")).toHaveValue(8);
    expect(labelled("Split by")).toHaveValue("region");
    expect(labelled("Level 2, within the one above")).toHaveValue("product");
    expect(labelled("Weight by")).toHaveValue("volume");
    expect(screen.getByRole("button", { name: /^Fast/ })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("Fast mode")).toBeInTheDocument();
    expect(
      hooks.models.filter((model) =>
        (screen.getByRole("checkbox", { name: new RegExp(`^${model}\\b`) }) as HTMLInputElement)
          .checked,
      ),
    ).toEqual(FAST);

    press("Run forecast");

    expect(lastCall(hooks.start)).toEqual(DEFAULT_RUN);
    expect(hooks.batch).not.toHaveBeenCalled();
    expect(hooks.plan).not.toHaveBeenCalled();
  });

  it("restores the grouping and drivers saved with the dataset", async () => {
    await openDialog({ target: "sales", group_by: ["store", "region"], drivers: ["price", "gone"], aggregation: "mean" });

    press("Run forecast");

    expect(lastCall(hooks.start)).toEqual({
      ...DEFAULT_RUN,
      region_column: "store",
      category_column: "region",
      group_by: ["store", "region"],
      max_series: 200,
      driver_columns: ["price"],
      aggregation: "mean",
    });
  });

  it("drops a newly chosen measure from the levels, drivers and weight", async () => {
    await openDialog({ target: "sales", group_by: [], drivers: ["price"], aggregation: null });
    fill("Weight by", "price");
    fill("Measure", "price");

    press("Run forecast");

    expect(lastCall(hooks.start)).toEqual({
      ...DEFAULT_RUN,
      weight_column: null,
      target_column: "price",
    });
  });

  it("carries every edited setting into the run", async () => {
    await openDialog();
    fill("Run name", "  Q3 plan  ");
    fill("Time step", "monthly");
    fill("How far ahead", "12");
    fill("Confidence", "90");
    press("Move product up a level");
    tick("Forecast each one separately");
    fill("Repeated dates", "mean");
    fill("Missing periods", "zero");
    fill("Outliers", "winsorise");
    press(/^Balanced/);
    tick("ensemble");
    tick("units");
    press("Advanced settings & Hyperparameters");
    fill("What matters most", "rmse");
    tick("Automatically tune gradient boosting");
    fill("Model complexity", "5");
    fill("Learning rate", "0.2");
    fill("Outlier MAD threshold", "4");
    fill("Complexity penalty multiplier", "2");
    fill("Series limit", "900");

    press("Run forecast");

    expect(lastCall(hooks.start)).toEqual({
      ...DEFAULT_RUN,
      name: "Q3 plan",
      frequency: "monthly",
      horizon: 12,
      confidence_level: 0.9,
      region_column: "product",
      category_column: "region",
      group_by: ["product", "region"],
      gap_fill: "zero",
      outlier_treatment: "winsorise",
      max_folds: 5,
      max_series: 200,
      metric_weights: { wmape: 0.2, mase: 0.1, rmse: 0.7 },
      gbm_max_depth: 5,
      gbm_learning_rate: 0.2,
      candidate_models: [
        "naive",
        "seasonal_naive",
        "holt_winters",
        "ets",
        "theta",
        "croston",
        "sarimax",
        "gradient_boosting",
        "ensemble",
      ],
      driver_columns: ["units"],
      outlier_mad_threshold: 4,
      complexity_penalty_scale: 2,
      aggregation: "mean",
    });
  });

  it("turns a manual change after a preset into a custom selection", async () => {
    await openDialog();
    tick("theta");
    expect(screen.getByText("4 of 10 selected")).toBeInTheDocument();
    press("Advanced settings & Hyperparameters");
    fill("How many tests", "7");

    press("Run forecast");

    expect(lastCall(hooks.start)).toMatchObject({
      max_folds: 7,
      candidate_models: ["naive", "seasonal_naive", "ets", "croston"],
    });
  });

  it("starts a batch when more than one measure is chosen", async () => {
    await openDialog();
    press("units");
    const table = screen.getByRole("table");
    fireEvent.change(within(table).getAllByRole("combobox")[1]!, { target: { value: "max" } });
    fill("Unit for sales", " USD ");
    fill("Unit for units", "pcs");
    fill("Measure", "price");

    press("Run 2 forecasts");

    const { target_column, aggregation, ...settings } = DEFAULT_RUN;
    void target_column;
    void aggregation;
    expect(lastCall(hooks.batch)).toEqual({
      ...settings,
      measures: [
        { target_column: "price", aggregation: "sum", unit: undefined },
        { target_column: "units", aggregation: "max", unit: "pcs" },
      ],
    });
    expect(hooks.start).not.toHaveBeenCalled();
  });

  it("saves a plan when the run repeats", async () => {
    await openDialog();
    fill("Run name", "");
    fill("On a schedule", "1440");
    tick("When this dataset gets new data");

    press("Run and repeat");

    expect(lastCall(hooks.plan)).toEqual({
      name: "Sales · sales",
      run: { ...DEFAULT_RUN, name: undefined },
      interval_minutes: 1440,
      on_new_data: true,
    });
    expect(hooks.start).not.toHaveBeenCalled();
  });

  it("leaves out a preset's models that the server cannot run", async () => {
    await openDialog(null, ["croston"]);

    expect(screen.getByRole("checkbox", { name: /^croston\b/ })).toBeDisabled();
    press("Run forecast");

    expect(lastCall(hooks.start)).toMatchObject({
      candidate_models: ["naive", "seasonal_naive", "ets", "theta"],
    });
  });

  it("refuses to run with nothing to backtest", async () => {
    await openDialog();
    for (const model of FAST) tick(model);

    press("Run forecast");

    expect(screen.getByRole("alert")).toHaveTextContent(
      "Tick at least one candidate model — there is nothing to backtest.",
    );
    expect(hooks.start).not.toHaveBeenCalled();
  });
});

describe("a run that cannot start", () => {
  const NOTHING_TO_BACKTEST = "Tick at least one candidate model — there is nothing to backtest.";

  it("says why beside the Run button, marks the models and puts the cursor there", async () => {
    const scrolled = vi.fn();
    Element.prototype.scrollIntoView = scrolled;
    await openDialog();
    for (const model of FAST) tick(model);

    press("Run forecast");

    const footer = screen.getByRole("button", { name: "Run forecast" }).parentElement!;
    expect(within(footer).getByRole("alert")).toHaveTextContent(NOTHING_TO_BACKTEST);

    const models = screen.getByRole("group", { name: "Candidate models" });
    expect(models).toHaveAccessibleDescription(NOTHING_TO_BACKTEST);
    expect(document.activeElement).toBe(within(models).getAllByRole("checkbox")[0]);
    expect(scrolled).toHaveBeenCalled();
  });

  it("marks the dataset field when no dataset is chosen", async () => {
    hooks.dataset = null;
    act(() => ui().openModal("configure-forecast"));
    render(<ForecastModal />);

    press("Run forecast");

    const dataset = labelled("Dataset");
    expect(document.activeElement).toBe(dataset);
    expect(dataset.closest("[data-run-field]")).toHaveTextContent("Choose a dataset to forecast.");
    expect(screen.getByRole("alert")).toHaveTextContent("Choose a dataset to forecast.");
    expect(hooks.start).not.toHaveBeenCalled();
  });

  it("takes the message away as soon as the form is changed", async () => {
    await openDialog();
    for (const model of FAST) tick(model);
    press("Run forecast");
    expect(screen.getByRole("alert")).toBeInTheDocument();

    tick("theta");

    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows what the server said beside the Run button", async () => {
    hooks.start.mockImplementation(
      (_run: unknown, options: { onError: (error: unknown) => void }) =>
        act(() => options.onError(new Error("This dataset has no rows after 2026."))),
    );
    await openDialog();

    press("Run forecast");

    const footer = screen.getByRole("button", { name: "Run forecast" }).parentElement!;
    expect(within(footer).getByRole("alert")).toHaveTextContent(
      "This dataset has no rows after 2026.",
    );
  });

  it("says in words why Run is switched off, with a way to the data check", async () => {
    hooks.quality = {
      blocked: true,
      issues: [
        {
          code: "too_short",
          severity: "severe",
          message: "Only 3 periods of history — a forecast needs at least 8.",
          remedy: "Upload more history.",
          count: 1,
        },
      ],
      grouping: null,
    };
    await openDialog();

    const run = screen.getByRole("button", { name: "Run forecast" });
    expect(run).toBeDisabled();
    expect(within(run.parentElement!).getByRole("status")).toHaveTextContent(
      "Only 3 periods of history — a forecast needs at least 8.",
    );

    press("Show the data check");

    expect((document.activeElement as HTMLElement).dataset.runField).toBe("quality");
  });

  it("says in words why a grouping is refused, with a way to it", async () => {
    hooks.quality = {
      blocked: false,
      issues: [],
      grouping: {
        columns: ["region", "product"],
        series_count: 9000,
        series_limit: 200,
        own_models: 199,
        pooled_series: 8801,
        admission: "refuse",
        message: "9,000 series is more than one run can forecast. Split by fewer columns.",
      },
    };
    await openDialog();
    tick("Forecast each one separately");

    const run = screen.getByRole("button", { name: "Run forecast" });
    expect(run).toBeDisabled();
    expect(within(run.parentElement!).getByRole("status")).toHaveTextContent(
      "9,000 series is more than one run can forecast.",
    );

    press("Show the grouping");

    expect(document.activeElement).toBe(
      screen.getByRole("checkbox", { name: /^Forecast each one separately\b/ }),
    );
  });
});

const RUN_A = "11111111-2222-4333-8444-555555555555";
const RUN_B = "22222222-3333-4444-8555-666666666666";
const BATCH = "44444444-5555-4666-8777-888888888888";

const ui = () => useUiStore.getState();
const asked = () => useConfirmStore.getState().request;

async function answer(discard: boolean) {
  await act(async () => {
    useConfirmStore.getState().resolve(discard);
  });
}

async function closeWithTheCross() {
  await act(async () => {
    fireEvent.click(screen.getByLabelText("Close"));
  });
}

describe("closing the run dialog", () => {
  it("closes without a question when nothing was changed from what the dataset seeded", async () => {
    await openDialog();

    await closeWithTheCross();

    expect(asked()).toBeNull();
    expect(ui().modal).toBe("none");
  });

  it("asks before throwing away a changed setting, and keeps it when told to", async () => {
    await openDialog();
    fill("How far ahead", "12");

    await closeWithTheCross();

    expect(asked()?.confirmLabel).toBe("Discard");
    expect(ui().modal).toBe("configure-forecast");

    await answer(false);
    expect(ui().modal).toBe("configure-forecast");
    expect(labelled("How far ahead")).toHaveValue(12);
  });

  it("closes once discarding is confirmed", async () => {
    await openDialog();
    tick("theta");

    await closeWithTheCross();
    await answer(true);

    expect(ui().modal).toBe("none");
  });

  it("asks on Escape too", async () => {
    await openDialog();
    fill("Run name", "Q3 plan");

    await act(async () => {
      fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
    });

    expect(asked()?.confirmLabel).toBe("Discard");
    expect(ui().modal).toBe("configure-forecast");
    await answer(false);
  });

  it("takes Cancel at its word", async () => {
    await openDialog();
    fill("Run name", "Q3 plan");

    press("Cancel");

    expect(asked()).toBeNull();
    expect(ui().modal).toBe("none");
  });

  it("has nothing left to discard once the run has started", async () => {
    starting(hooks.start, { id: RUN_A, name: "Q3 plan" });
    await openDialog();
    fill("Run name", "Q3 plan");
    press("Run forecast");

    await closeWithTheCross();

    expect(asked()).toBeNull();
    expect(ui().modal).toBe("none");
  });

  it("asks before leaving a run's progress when a half-filled form is behind it", async () => {
    watchRun(RUN_A, { stage: "fitting" });
    await openDialog();
    fill("Run name", "Q3 plan");
    act(() => ui().openTracked("run", RUN_A));

    await act(async () => {
      press("Run in background");
    });

    expect(asked()?.confirmLabel).toBe("Discard");
    await answer(false);
    expect(ui().modal).toBe("configure-forecast");

    press("New forecast");
    expect(labelled("Run name")).toHaveValue("Q3 plan");
  });
});

function watchRun(id: string, progress: Partial<ForecastProgress>, name = "Earlier forecast") {
  act(() => {
    ui().track({ kind: "run", id, name });
    useForecastActivity.setState((state) => ({
      runs: {
        ...state.runs,
        [id]: { progress: { ...IDLE_PROGRESS, status: "running", ...progress }, run: undefined },
      },
    }));
  });
}

function showBatch(state: ForecastBatch["state"], counts: ForecastBatch["counts"], lost = false) {
  act(() =>
    useForecastActivity.setState({
      batches: {
        [BATCH]: {
          batch: {
            id: BATCH,
            dataset_id: "d1",
            name: "Sales batch",
            created_at: "2026-01-01T00:00:00Z",
            measures: [],
            counts,
            state,
          },
          lost,
          heardAt: null,
        },
      },
    }),
  );
}

function starting(spy: ReturnType<typeof vi.fn>, started: { id: string; name: string }) {
  spy.mockImplementation((_payload: unknown, options: { onSuccess: (run: unknown) => void }) =>
    act(() => options.onSuccess(started)),
  );
}

describe("starting a forecast while another runs", () => {
  it("opens the form, not the running forecast's progress", async () => {
    watchRun(RUN_A, { stage: "fitting", progress: 0.6 });

    await openDialog();

    expect(labelled("Run name")).toHaveValue("Sales forecast");
    expect(screen.queryByRole("progressbar")).toBeNull();
    expect(screen.getByRole("button", { name: "Run forecast" })).toBeEnabled();
  });

  it("starts the second forecast and watches both", async () => {
    watchRun(RUN_A, { stage: "fitting", progress: 0.6 });
    starting(hooks.start, { id: RUN_B, name: "Sales forecast" });
    await openDialog();

    press("Run forecast");

    expect(ui().tracked.map((item) => item.id)).toEqual([RUN_A, RUN_B]);
    expect(ui().trackedDetail).toEqual({ kind: "run", id: RUN_B });
    expect(screen.getByRole("progressbar")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Run forecast" })).toBeNull();
    expect(screen.getByRole("button", { name: "Run in background" })).toBeInTheDocument();
  });

  it("goes back to the form, as it was left, for a third", async () => {
    starting(hooks.start, { id: RUN_A, name: "Q3 plan" });
    await openDialog();
    fill("Run name", "Q3 plan");
    fill("How far ahead", "12");
    press("Run forecast");

    press("New forecast");

    expect(labelled("Run name")).toHaveValue("Q3 plan");
    expect(labelled("How far ahead")).toHaveValue(12);
    expect(ui().tracked.map((item) => item.id)).toEqual([RUN_A]);
  });

  it("keeps watching a run that is sent to the background", async () => {
    starting(hooks.start, { id: RUN_A, name: "Sales forecast" });
    await openDialog();
    press("Run forecast");

    press("Run in background");

    expect(ui().modal).toBe("none");
    expect(ui().tracked.map((item) => item.id)).toEqual([RUN_A]);
  });
});

describe("one forecast's progress in the dialog", () => {
  async function openProgress(id: string, progress: Partial<ForecastProgress>) {
    hooks.dataset = dataset();
    watchRun(id, progress);
    act(() => ui().openTracked("run", id));
    render(<ForecastModal />);
    await screen.findByRole("progressbar");
  }

  it("names the run and the stage it is at", async () => {
    await openProgress(RUN_A, { stage: "backtesting", progress: 0.35 });

    expect(screen.getByRole("dialog", { name: "Earlier forecast" })).toBeInTheDocument();
    expect(screen.getAllByText("Backtesting candidate models").length).toBeGreaterThan(0);
    expect(screen.getByText("35%")).toBeInTheDocument();
  });

  it("cancels the run on show, after asking", async () => {
    watchRun(RUN_B, { stage: "fitting" }, "Other forecast");
    await openProgress(RUN_A, { stage: "backtesting" });

    press("Cancel forecast");
    expect(hooks.cancel).not.toHaveBeenCalled();
    press("Yes, cancel it");

    expect(hooks.cancel.mock.calls[0]![0]).toBe(RUN_A);
  });

  it("says a run with no update for a minute is slow, not stuck", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      await openProgress(RUN_A, { stage: "fitting", heardAt: Date.now() });
      expect(screen.queryByText(/No update for a minute/)).toBeNull();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(61_000);
      });

      expect(
        screen.getByText("No update for a minute — still working, slower than usual."),
      ).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Cancel forecast" })).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("says it lost track of a run instead of spinning, and offers a way out", async () => {
    await openProgress(RUN_A, { stage: "fitting", isLost: true });

    expect(screen.getByText("Lost track of this run")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel forecast" })).toBeNull();
    expect(screen.getByRole("button", { name: "Open in Reports" })).toBeInTheDocument();

    press("Stop watching");

    expect(ui().tracked).toEqual([]);
    expect(ui().modal).toBe("none");
  });

  it("shows a cancelled run as cancelled and offers to run it again", async () => {
    await openProgress(RUN_A, { status: "failed", stage: "cancelled", error: "Cancelled." });

    expect(screen.getByText("Cancelled")).toBeInTheDocument();
    expect(screen.getByText("Cancelled.").className).not.toContain("negative");

    press("Retry");
    expect(hooks.retryRun.mock.calls[0]![0]).toBe(RUN_A);
  });

  it("stops watching a finished run once it has been looked at", async () => {
    await openProgress(RUN_A, { status: "completed", stage: "complete", progress: 1 });
    act(() => ui().settleTracked("run", RUN_A, "completed"));

    press("View forecast");

    expect(ui().runId).toBe(RUN_A);
    expect(ui().tracked).toEqual([]);
    expect(ui().modal).toBe("none");
  });

  it("keeps a failed run in the tray when its details are closed", async () => {
    await openProgress(RUN_A, { status: "failed", stage: "failed", error: "No history." });
    act(() => ui().settleTracked("run", RUN_A, "failed"));

    fireEvent.click(screen.getByText("Close"));

    expect(ui().modal).toBe("none");
    expect(ui().tracked.map((item) => item.id)).toEqual([RUN_A]);
  });
});

describe("a batch sent to the background", () => {
  it("is still watched, and reopens with its retry for the measures that failed", async () => {
    starting(hooks.batch, { id: BATCH, name: "Sales batch" });
    await openDialog();
    press("units");
    press("Run 2 forecasts");
    showBatch("running", { all: 2, completed: 0, failed: 0, active: 2 });

    expect(ui().trackedDetail).toEqual({ kind: "batch", id: BATCH });
    press("Run in background");

    expect(ui().modal).toBe("none");
    expect(ui().tracked).toMatchObject([{ kind: "batch", id: BATCH, name: "Sales batch" }]);

    cleanup();
    showBatch("partial", { all: 2, completed: 1, failed: 1, active: 0 });
    act(() => {
      ui().settleTracked("batch", BATCH, "failed");
      ui().openTracked("batch", BATCH);
    });
    render(<ForecastModal />);

    fireEvent.click(await screen.findByRole("button", { name: "Retry failed" }));

    expect(hooks.retryBatch).toHaveBeenCalledWith(BATCH);
  });

  it("says so when the batch can no longer be read", async () => {
    hooks.dataset = dataset();
    act(() => {
      ui().track({ kind: "batch", id: BATCH, name: "Sales batch" });
      ui().openTracked("batch", BATCH);
    });
    showBatch("running", { all: 2, completed: 0, failed: 0, active: 2 }, true);
    render(<ForecastModal />);

    expect(await screen.findByText(/Lost track of these forecasts/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Open in Reports" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Stop watching" })).toBeInTheDocument();
  });
});
