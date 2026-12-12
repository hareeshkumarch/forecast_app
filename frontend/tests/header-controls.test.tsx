import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { RunControl, ScenarioControl } from "@/components/dashboard/header-controls";
import { useUiStore } from "@/stores/ui-store";

const hooks = vi.hoisted(() => ({ runs: [] as Record<string, unknown>[], completed: 0 }));

vi.mock("@/hooks/use-dashboard", () => ({
  PICKER_LIMIT: 50,
  downloadExport: vi.fn(),
  useHealth: () => ({ data: undefined, isLoading: false, isError: false, dataUpdatedAt: 0 }),
  useSummary: () => ({ data: { run_id: "run-1", run_name: "Run 1" } }),
  useForecastRuns: () => ({
    data: {
      rows: hooks.runs,
      counts: { all: hooks.completed, completed: hooks.completed, active: 0, failed: 0 },
    },
  }),
}));

function completedRuns(count: number) {
  return Array.from({ length: count }, (_, index) => ({
    id: `run-${index + 1}`,
    name: `Run ${index + 1}`,
    status: "completed",
    created_at: "2026-03-01T09:00:00Z",
    selected_model: "sarimax",
  }));
}

async function openMenu(runs: number, pinned: string | null, total = runs) {
  hooks.runs = completedRuns(runs);
  hooks.completed = total;
  useUiStore.setState({ runId: pinned });
  render(<RunControl />);
  screen.getByRole("button").focus();
  await userEvent.keyboard("{Enter}");
  return screen.getAllByRole("menuitemradio");
}

function chosen() {
  return screen.getAllByRole("menuitemradio").filter((item) => item.getAttribute("aria-checked") === "true");
}

beforeEach(() => {
  useUiStore.setState({ runId: null, view: "base" });
});

describe("the run menu", () => {
  it("checks Latest run while no run is pinned", async () => {
    await openMenu(3, null);

    expect(chosen()).toHaveLength(1);
    expect(chosen()[0]).toHaveTextContent("Latest run");
    expect(chosen()[0]!.querySelector("svg")).not.toBeNull();
  });

  it("checks the pinned run and nothing else", async () => {
    const items = await openMenu(3, "run-2");

    expect(chosen()).toHaveLength(1);
    expect(chosen()[0]).toHaveTextContent("Run 2");
    expect(items.filter((item) => item.querySelector("svg"))).toEqual(chosen());
  });

  it("names each run's model properly", async () => {
    const items = await openMenu(1, null);

    expect(items[1]).toHaveTextContent("SARIMAX");
  });

  it("pins the run that is picked", async () => {
    await openMenu(3, null);

    await userEvent.click(screen.getByRole("menuitemradio", { name: /Run 3/ }));

    expect(useUiStore.getState().runId).toBe("run-3");
  });

  it("says how many runs it is showing when there are more than eight", async () => {
    const items = await openMenu(12, null);

    expect(items).toHaveLength(9);
    expect(screen.getByText("Showing the 8 newest of 12")).toBeInTheDocument();
  });

  it("counts the completed runs it has not loaded", async () => {
    await openMenu(12, null, 140);

    expect(screen.getByText("Showing the 8 newest of 140")).toBeInTheDocument();
  });

  it("stays quiet about the count when every run fits", async () => {
    await openMenu(8, null);

    expect(screen.queryByText(/Showing the/)).toBeNull();
  });

  it("keeps a pinned run in the menu when it is older than the eight newest", async () => {
    const items = await openMenu(12, "run-11");

    expect(items).toHaveLength(10);
    expect(chosen()).toHaveLength(1);
    expect(chosen()[0]).toHaveTextContent("Run 11");
  });

  it("keeps a pinned run in the menu when it was never loaded", async () => {
    await openMenu(12, "run-99");

    expect(chosen()).toHaveLength(1);
    expect(chosen()[0]).toHaveTextContent("Selected run");
  });
});

describe("the scenario menu", () => {
  it("checks the scenario on show and switches to the one picked", async () => {
    useUiStore.setState({ view: "worst" });
    render(<ScenarioControl />);
    screen.getByRole("button").focus();
    await userEvent.keyboard("{Enter}");

    expect(chosen()).toHaveLength(1);
    expect(chosen()[0]).toHaveTextContent("Worst Case");

    await userEvent.click(screen.getByRole("menuitemradio", { name: /Best Case/ }));

    expect(useUiStore.getState().view).toBe("best");
  });
});
