import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { BatchProgress } from "@/components/dashboard/batch-progress";
import { cn } from "@/lib/utils";
import type { BatchMeasureState, ForecastBatch, ForecastRun } from "@/types/api";

vi.mock("@/hooks/use-dashboard", () => ({ downloadCombinedExport: vi.fn() }));

function measure(
  target: string,
  run: Partial<ForecastRun> | null,
  queueAhead?: number | null,
): BatchMeasureState {
  return {
    target_column: target,
    aggregation: "sum",
    unit: null,
    attempts: 1,
    run: run as ForecastRun | null,
    queue_ahead: queueAhead,
  };
}

function batch(measures: BatchMeasureState[]): ForecastBatch {
  return {
    id: "b1",
    dataset_id: "d1",
    name: "Sales batch",
    created_at: "2026-01-01T00:00:00Z",
    measures,
    counts: { all: measures.length, completed: 0, active: measures.length, failed: 0 },
    state: "running",
  };
}

function row(target: string): HTMLElement {
  return screen.getByText(target).closest("li") as HTMLElement;
}

describe("batch progress", () => {
  it("says a waiting measure is queued instead of showing it part-way through", () => {
    render(
      <BatchProgress
        batch={batch([
          measure("sales", { status: "running", progress: 0.64, stage: "backtesting" }),
          measure("units", { status: "running", progress: 0.22, stage: "waiting" }, 2),
          measure("price", { status: "running", progress: 0.22, stage: "waiting" }, 0),
          measure("volume", { status: "pending", progress: 0, stage: "queued" }),
        ])}
      />,
    );

    expect(within(row("sales")).getByText("64%")).toBeTruthy();
    expect(within(row("sales")).getByText(/Backtesting candidate models/)).toBeTruthy();
    expect(within(row("sales")).getByRole("progressbar").getAttribute("aria-valuenow")).toBe("64");

    expect(within(row("units")).getByText("Queued · 2 ahead")).toBeTruthy();
    expect(within(row("units")).queryByText("22%")).toBeNull();
    expect(within(row("units")).getByRole("progressbar").getAttribute("aria-valuenow")).toBeNull();
    expect(within(row("price")).getByText("Queued · next in line")).toBeTruthy();
    expect(within(row("volume")).getByText("Queued")).toBeTruthy();
  });

  it("names how a finished measure ended", () => {
    render(
      <BatchProgress
        batch={batch([
          measure("sales", { status: "completed", progress: 1, stage: "complete" }),
          measure("units", { status: "failed", progress: 1, stage: "failed", error_message: "No data." }),
          measure("price", { status: "failed", progress: 0.4, stage: "cancelled" }),
        ])}
      />,
    );

    expect(within(row("sales")).getByText("Completed")).toBeTruthy();
    expect(within(row("units")).getByText("Failed")).toBeTruthy();
    expect(within(row("price")).getByText("Cancelled")).toBeTruthy();
    expect(screen.queryAllByRole("progressbar")).toEqual([]);
  });
});

describe("class merging", () => {
  it("keeps the queued stripe together with the colour under it", () => {
    const merged = cn("h-full bg-accent", "animate-queue-stripe bg-queue-stripe bg-stripe");

    for (const name of ["bg-accent", "bg-queue-stripe", "bg-stripe"]) {
      expect(merged.split(" ")).toContain(name);
    }
  });
});
