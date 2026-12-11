import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useContext } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ForecastModal } from "@/components/dashboard/forecast-modal";
import { FieldContext } from "@/components/ui/primitives";
import type { SelectOption } from "@/components/ui/select";
import { useUiStore } from "@/stores/ui-store";
import type { DatasetColumn, DatasetDetail, ModelKind, RunDefaults } from "@/types/api";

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
  start: vi.fn(),
  batch: vi.fn(),
  plan: vi.fn(),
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
    data: { blocked: false, issues: [], grouping: null },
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
    useRetryForecastBatch: () => mutation(vi.fn()),
    useCancelForecastRun: () => mutation(vi.fn()),
    useForecastBatch: () => ({ data: undefined }),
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
  hooks.start.mockReset();
  hooks.batch.mockReset();
  hooks.plan.mockReset();
  act(() => {
    useUiStore.getState().closeModal();
    useUiStore.getState().setActiveRun(null);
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
      metric_weights: { wmape: 0.2, smape: 0.1, rmse: 0.7 },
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

    expect(
      screen.getByText("Tick at least one candidate algorithm — there is nothing to backtest."),
    ).toBeInTheDocument();
    expect(hooks.start).not.toHaveBeenCalled();
  });
});
