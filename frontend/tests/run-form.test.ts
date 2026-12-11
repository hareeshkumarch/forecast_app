import { describe, expect, it } from "vitest";

import {
  INITIAL_RUN_FORM,
  NONE,
  RUN_MODELS,
  runFormReducer,
  type RunForm,
} from "@/components/dashboard/run-form";
import type { DatasetDetail } from "@/types/api";

function form(changes: Partial<RunForm> = {}): RunForm {
  return { ...INITIAL_RUN_FORM, ...changes };
}

describe("the run form", () => {
  it("removes a level when it is set to none and replaces it otherwise", () => {
    const start = form({ levels: ["region", "product", "store"] });

    expect(runFormReducer(start, { type: "level", index: 1, name: NONE }).levels).toEqual([
      "region",
      "store",
    ]);
    expect(runFormReducer(start, { type: "level", index: 2, name: "channel" }).levels).toEqual([
      "region",
      "product",
      "channel",
    ]);
  });

  it("swaps a level with the one above it", () => {
    const start = form({ levels: ["region", "product", "store"] });

    expect(runFormReducer(start, { type: "raise", index: 2 }).levels).toEqual([
      "region",
      "store",
      "product",
    ]);
  });

  it("unticks an extra measure without forgetting how it was combined", () => {
    const start = form({ extraMeasures: ["units"], measureAggregations: { units: "max" } });

    const next = runFormReducer(start, { type: "measure", name: "units", dataset: undefined });

    expect(next.extraMeasures).toEqual([]);
    expect(next.measureAggregations).toEqual({ units: "max" });
  });

  it("keeps a preset's models until one is changed by hand", () => {
    const preset = runFormReducer(form(), { type: "preset", mode: "thorough" });
    expect(preset).toMatchObject({ runMode: "thorough", maxFolds: 8 });
    expect(preset.selectedModels).toEqual(RUN_MODELS.thorough);

    const custom = runFormReducer(preset, { type: "model", model: "prophet", on: false });
    expect(custom.runMode).toBe("custom");
    expect(custom.selectedModels).not.toContain("prophet");
  });

  it("seeds an empty grouping from a dataset with no dimensions", () => {
    const dataset = {
      name: "Plain",
      frequency: null,
      horizon: null,
      target_column: null,
      run_defaults: null,
      columns: [],
    } as unknown as DatasetDetail;

    expect(runFormReducer(form({ levels: ["old"] }), { type: "dataset", dataset })).toMatchObject({
      name: "Plain forecast",
      frequency: "monthly",
      horizon: 6,
      levels: [],
      forecastEach: false,
      weightColumn: NONE,
      targetColumn: "",
      aggregation: "sum",
    });
  });
});
