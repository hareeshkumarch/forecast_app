import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ForecastVsActual } from "@/components/charts/forecast-vs-actual";
import { BreakdownPanel } from "@/components/dashboard/breakdown-panel";
import { ModelDetailModal } from "@/components/dashboard/model-detail-modal";
import { useUiStore } from "@/stores/ui-store";

type Tooltip = { formatter: (params: unknown) => string };
type DrawnChart = { ariaLabel: string; option: { tooltip: Tooltip; yAxis?: { data: string[] } } };

const state = vi.hoisted(() => ({
  points: undefined as unknown,
  breakdown: undefined as unknown,
  metrics: undefined as unknown,
  charts: [] as unknown[],
}));

vi.mock("@/components/charts/echart", () => ({
  EChart: (props: { ariaLabel: string }) => {
    state.charts.push(props);
    return <div role="img" aria-label={props.ariaLabel} />;
  },
}));

vi.mock("@/hooks/use-dashboard", () => {
  const settled = (data: unknown) => ({
    data,
    isLoading: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
  });
  return {
    downloadExport: vi.fn(),
    useSummary: () => ({ data: { run_id: "run-1", run_name: "Run 1" } }),
    useForecastPoints: () => settled(state.points),
    useBreakdown: () => settled(state.breakdown),
    useForecastMetrics: () => settled(state.metrics),
  };
});

function monthlyPoints(history: number, horizon: number) {
  return {
    run_id: "run-1",
    frequency: "monthly",
    confidence_level: 0.8,
    boundary_index: history,
    points: Array.from({ length: history + horizon }, (_, index) => {
      const ahead = index >= history;
      const period = new Date(Date.UTC(2015, index, 1)).toISOString().slice(0, 10);
      return {
        period,
        kind: ahead ? "forecast" : "actual",
        actual: ahead ? null : 100 + index,
        forecast: ahead ? 100 + index : null,
        lower_bound: ahead ? 90 + index : null,
        upper_bound: ahead ? 110 + index : null,
        best_case: ahead ? 110 + index : null,
        base_case: ahead ? 100 + index : null,
        worst_case: ahead ? 90 + index : null,
      };
    }),
  };
}

function breakdownOf(labels: string[], currency = true) {
  return {
    run_id: "run-1",
    column: "region",
    label: "Region",
    source: "region",
    currency,
    total: 2_400_000 * labels.length,
    rows: labels.map((label, index) => ({
      label,
      forecast: 2_400_000 - index,
      share: 100 / labels.length,
      prior: null,
      change: null,
      accuracy: null,
      accuracy_measured: false,
      actual: null,
    })),
  };
}

function candidate(model: string, params: Record<string, unknown>) {
  return {
    id: model,
    model,
    rank: 1,
    selected: false,
    mae: 1,
    rmse: 1,
    smape: 1,
    wmape: 1,
    mase: 0.9,
    winkler: 1,
    score: 1,
    folds: 3,
    fit_seconds: 1,
    params,
    failed: false,
    failure_reason: null,
    folds_planned: 3,
    folds_failed: 0,
    folds_unconverged: 0,
    budget_seconds: 60,
    stopped_by_budget: false,
  };
}

function lastChart(): DrawnChart {
  return state.charts[state.charts.length - 1] as DrawnChart;
}

const REGION = { column: "region", label: "Region", source: "region", cardinality: 3 } as const;

beforeEach(() => {
  state.charts = [];
  useUiStore.setState({ view: "base", modal: "none" });
});

describe("the forecast chart", () => {
  it("says how much of the history it is showing", () => {
    state.points = monthlyPoints(60, 6);
    render(<ForecastVsActual />);

    expect(
      screen.getByText("Last 18 of 60 months of history. Enlarge to see everything."),
    ).toBeInTheDocument();
  });

  it("says nothing when the whole history fits", () => {
    state.points = monthlyPoints(12, 6);
    render(<ForecastVsActual />);

    expect(screen.queryByText(/of history/)).toBeNull();
  });

  it("keeps the count beside the windows of the enlarged chart until everything is shown", async () => {
    state.points = monthlyPoints(60, 6);
    render(<ForecastVsActual />);
    await userEvent.click(screen.getByRole("button", { name: "Enlarge forecast vs actual" }));
    const dialog = within(screen.getByRole("dialog"));

    expect(dialog.getByText("Last 18 of 60 months of history")).toBeInTheDocument();

    await userEvent.click(dialog.getByRole("button", { name: "Last year" }));
    expect(dialog.getByText("Last 12 of 60 months of history")).toBeInTheDocument();

    await userEvent.click(dialog.getByRole("button", { name: "Everything" }));
    expect(dialog.queryByText(/of history/)).toBeNull();
  });
});

describe("the breakdown panel", () => {
  it("says it draws the top 8 when there are more values than that", () => {
    state.breakdown = breakdownOf(Array.from({ length: 23 }, (_, index) => `Region ${index + 1}`));
    render(<BreakdownPanel breakdown={REGION} />);

    expect(screen.getByText("Top 8 of 23 values")).toBeInTheDocument();
    expect(lastChart().option.yAxis?.data).toHaveLength(8);
  });

  it("gives the count alone when every value is drawn", () => {
    state.breakdown = breakdownOf(["EMEA", "AMER", "APAC"]);
    render(<BreakdownPanel breakdown={REGION} />);

    expect(screen.getByText("3 values, largest first")).toBeInTheDocument();
  });

  it("formats a slice's tooltip the way its legend does", () => {
    state.breakdown = breakdownOf(["EMEA", "AMER", "APAC"]);
    render(<BreakdownPanel breakdown={REGION} />);

    const tooltip = lastChart().option.tooltip.formatter({ name: "EMEA", color: "#0284c7" });

    expect(tooltip).toContain("EMEA");
    expect(tooltip).toContain("$2.40M");
    expect(tooltip).toContain("33.3%");
    expect(tooltip).not.toContain("2400000");
  });

  it("formats a bar's tooltip without a currency symbol when the measure is not money", () => {
    state.breakdown = breakdownOf(Array.from({ length: 9 }, (_, index) => `Region ${index + 1}`), false);
    render(<BreakdownPanel breakdown={REGION} />);

    const tooltip = lastChart().option.tooltip.formatter([{ dataIndex: 7 }]);

    expect(tooltip).toContain("Region 1");
    expect(tooltip).toContain("2.40M");
    expect(tooltip).not.toContain("$");
  });

  it("keeps markup in a value's name out of the tooltip", () => {
    state.breakdown = breakdownOf(["<img src=x onerror=alert(1)>", "AMER"]);
    render(<BreakdownPanel breakdown={REGION} />);

    const tooltip = lastChart().option.tooltip.formatter({ name: "<img src=x onerror=alert(1)>" });

    expect(tooltip).toContain("&lt;img src=x onerror=alert(1)&gt;");
    expect(tooltip).not.toContain("<img");
  });
});

describe("the model detail", () => {
  function open(candidates: unknown[]) {
    state.metrics = {
      run_id: "run-1",
      selected_model: "sarimax",
      selection_rationale: null,
      leading_columns: [],
      frequency: "monthly",
      scoring_rule: "balanced",
      horizon: 6,
      validated_horizon: 6,
      validation_scope: null,
      metrics: [],
      candidates,
    };
    useUiStore.setState({ modal: "model-detail" });
    render(<ModelDetailModal />);
  }

  it("says how many of the drivers offered a model used, and names them", () => {
    open([
      candidate("sarimax", { drivers_offered: 4, drivers_used: ["promo (lag 2)", "price (lag 0)"] }),
      candidate("gradient_boosting", { drivers_offered: 3, drivers_used: ["driver_ad_spend_lag_1"] }),
    ]);

    expect(
      screen.getByText("Used 2 of 4 drivers offered: promo (2 months earlier), price."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Used 1 of 3 drivers offered: ad_spend (1 month earlier)."),
    ).toBeInTheDocument();
  });

  it("says so when a model used none of the drivers it was offered", () => {
    open([candidate("sarimax", { drivers_offered: 2, drivers_used: [] })]);

    expect(screen.getByText("Used 0 of 2 drivers offered.")).toBeInTheDocument();
  });

  it("says nothing about drivers for a model that was offered none", () => {
    open([candidate("theta", {}), candidate("sarimax", { drivers_offered: 0, drivers_used: [] })]);

    expect(screen.queryByText(/drivers? offered/)).toBeNull();
  });
});
