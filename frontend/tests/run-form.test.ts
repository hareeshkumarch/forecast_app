import { describe, expect, it } from "vitest";

import {
  INITIAL_RUN_DRAFT,
  INITIAL_RUN_FORM,
  NONE,
  RUN_MODELS,
  isEdited,
  runDraftReducer,
  runFormReducer,
  runSettings,
  type RunForm,
} from "@/components/dashboard/run-form";
import type { DatasetDetail, LlmRunFields } from "@/types/api";

const NO_LLM: LlmRunFields = {
  llm_provider: null,
  llm_api_key: null,
  llm_model: null,
  llm_base_url: null,
  llm_input_cost_per_million: null,
  llm_output_cost_per_million: null,
};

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

  it("counts only what the user changed as edited, not what the dataset seeded", () => {
    const dataset = {
      name: "Sales",
      frequency: "weekly",
      horizon: 8,
      target_column: "sales",
      run_defaults: null,
      columns: [],
    } as unknown as DatasetDetail;

    const seeded = runDraftReducer(INITIAL_RUN_DRAFT, {
      type: "seed",
      action: { type: "dataset", dataset },
    });
    expect(seeded.form.name).toBe("Sales forecast");
    expect(isEdited(seeded)).toBe(false);

    const edited = runDraftReducer(seeded, {
      type: "edit",
      action: { type: "patch", changes: { horizon: 12 } },
    });
    expect(isEdited(edited)).toBe(true);

    const lateSeed = runDraftReducer(edited, {
      type: "seed",
      action: { type: "patch", changes: { seriesLimit: 200 } },
    });
    expect(lateSeed.form).toMatchObject({ horizon: 12, seriesLimit: 200 });
    expect(isEdited(lateSeed)).toBe(true);

    const putBack = runDraftReducer(lateSeed, {
      type: "edit",
      action: { type: "patch", changes: { horizon: 8 } },
    });
    expect(isEdited(putBack)).toBe(false);
  });

  it("has nothing left to lose once its settings have been sent", () => {
    const edited = runDraftReducer(INITIAL_RUN_DRAFT, {
      type: "edit",
      action: { type: "preset", mode: "thorough" },
    });
    expect(isEdited(edited)).toBe(true);

    const sent = runDraftReducer(edited, { type: "submitted" });

    expect(isEdited(sent)).toBe(false);
    expect(sent.form.runMode).toBe("thorough");
  });

  it("only weights metrics the server scores a model on", () => {
    const scorable = ["wmape", "mase", "rmse", "mae"];

    for (const metricFocus of ["wmape", "mase", "rmse"] as const) {
      const weights = runSettings(form({ metricFocus }), [], [], 0, NO_LLM).metric_weights ?? {};

      expect(Object.keys(weights).length).toBeGreaterThan(0);
      expect(Object.keys(weights).filter((metric) => !scorable.includes(metric))).toEqual([]);
    }
    expect(runSettings(form(), [], [], 0, NO_LLM).metric_weights).toBeUndefined();
  });
});
