import type { ForecastBatchPayload } from "@/lib/api";
import type {
  DatasetDetail,
  ForecastFrequency,
  GapFill,
  LlmRunFields,
  MeasureAggregation,
  ModelKind,
  OutlierTreatment,
} from "@/types/api";

export const NONE = "__none__";
export const NO_REPEAT = "never";
export const PLAIN = "__plain__";

export type MetricFocus = "balanced" | "wmape" | "mase" | "rmse";
export type RunMode = "fast" | "balanced" | "thorough" | "custom";
export type RunPreset = Exclude<RunMode, "custom">;

const METRIC_WEIGHTS: Record<Exclude<MetricFocus, "balanced">, Record<string, number>> = {
  wmape: { wmape: 0.7, mase: 0.2, rmse: 0.1 },
  mase: { wmape: 0.2, mase: 0.7, rmse: 0.1 },
  rmse: { wmape: 0.2, mase: 0.1, rmse: 0.7 },
};

const ALL_MODELS: { value: ModelKind; label: string }[] = [
  { value: "naive", label: "Naive" },
  { value: "seasonal_naive", label: "Seasonal Naive" },
  { value: "holt_winters", label: "Holt-Winters" },
  { value: "ets", label: "Auto-ETS" },
  { value: "theta", label: "Theta" },
  { value: "croston", label: "Croston (Intermittent)" },
  { value: "sarimax", label: "SARIMAX" },
  { value: "prophet", label: "Prophet" },
  { value: "gradient_boosting", label: "Gradient Boosting" },
  { value: "ensemble", label: "Ensemble" },
];

export const RUN_MODELS: Record<RunPreset, ModelKind[]> = {
  fast: ["naive", "seasonal_naive", "ets", "theta", "croston"],
  balanced: [
    "naive",
    "seasonal_naive",
    "holt_winters",
    "ets",
    "theta",
    "croston",
    "sarimax",
    "gradient_boosting",
  ],
  thorough: ALL_MODELS.map((model) => model.value),
};

export const RUN_MODE_COPY: Record<RunPreset, { label: string; hint: string; folds: number }> = {
  fast: { label: "Fast", hint: "Up to 5 models · 3 checks", folds: 3 },
  balanced: { label: "Balanced", hint: "Up to 8 models · 5 checks", folds: 5 },
  thorough: { label: "Thorough", hint: "All models · 8 checks", folds: 8 },
};

export interface RunForm {
  datasetId: string;
  name: string;
  frequency: ForecastFrequency;
  horizon: number;
  confidence: number;
  targetColumn: string;
  extraMeasures: string[];
  measureAggregations: Record<string, MeasureAggregation>;
  units: Record<string, string>;
  levels: string[];
  forecastEach: boolean;
  weightColumn: string;
  aggregation: MeasureAggregation;
  gapFill: GapFill;
  outlierTreatment: OutlierTreatment;
  repeatEvery: string;
  repeatOnNewData: boolean;
  llmProvider: string;
  maxFolds: number;
  seriesLimit: number;
  metricFocus: MetricFocus;
  gbmDepth: number;
  autoTuneGbm: boolean;
  gbmLearningRate: number;
  runMode: RunMode;
  selectedModels: ModelKind[];
  selectedDrivers: string[];
  plannedDrivers: string[];
  availabilityDriver: string;
  prophetCps: number;
  outlierMad: number;
  penaltyScale: number;
}

export const INITIAL_RUN_FORM: RunForm = {
  datasetId: "",
  name: "",
  frequency: "monthly",
  horizon: 6,
  confidence: 80,
  targetColumn: "",
  extraMeasures: [],
  measureAggregations: {},
  units: {},
  levels: [],
  forecastEach: false,
  weightColumn: NONE,
  aggregation: "sum",
  gapFill: "auto",
  outlierTreatment: "none",
  repeatEvery: NO_REPEAT,
  repeatOnNewData: false,
  llmProvider: PLAIN,
  maxFolds: 3,
  seriesLimit: 500,
  metricFocus: "balanced",
  gbmDepth: 3,
  autoTuneGbm: true,
  gbmLearningRate: 0.06,
  runMode: "fast",
  selectedModels: RUN_MODELS.fast,
  selectedDrivers: [],
  plannedDrivers: [],
  availabilityDriver: NONE,
  prophetCps: 0.05,
  outlierMad: 6.0,
  penaltyScale: 1.0,
};

export type RunFormAction =
  | { type: "patch"; changes: Partial<RunForm> }
  | { type: "dataset"; dataset: DatasetDetail }
  | { type: "target"; name: string; dataset: DatasetDetail | undefined }
  | { type: "measure"; name: string; dataset: DatasetDetail | undefined }
  | { type: "level"; index: number; name: string }
  | { type: "raise"; index: number }
  | { type: "preset"; mode: RunPreset }
  | { type: "model"; model: ModelKind; on: boolean }
  | { type: "folds"; folds: number };

export function runFormReducer(form: RunForm, action: RunFormAction): RunForm {
  switch (action.type) {
    case "patch":
      return { ...form, ...action.changes };
    case "dataset":
      return seeded(form, action.dataset);
    case "target":
      return {
        ...released(form, action.name),
        targetColumn: action.name,
        extraMeasures: without(form.extraMeasures, action.name),
        aggregation: savedAggregation(action.dataset, action.name),
      };
    case "measure":
      if (form.extraMeasures.includes(action.name)) {
        return { ...form, extraMeasures: without(form.extraMeasures, action.name) };
      }
      return {
        ...released(form, action.name),
        extraMeasures: [...form.extraMeasures, action.name],
        measureAggregations: {
          ...form.measureAggregations,
          [action.name]:
            form.measureAggregations[action.name] ?? savedAggregation(action.dataset, action.name),
        },
      };
    case "level":
      return {
        ...form,
        levels:
          action.name === NONE
            ? form.levels.filter((_, position) => position !== action.index)
            : form.levels.map((name, position) => (position === action.index ? action.name : name)),
      };
    case "raise": {
      const { levels } = form;
      const { index } = action;
      return {
        ...form,
        levels: [
          ...levels.slice(0, index - 1),
          ...levels.slice(index, index + 1),
          ...levels.slice(index - 1, index),
          ...levels.slice(index + 1),
        ],
      };
    }
    case "preset":
      return {
        ...form,
        runMode: action.mode,
        selectedModels: RUN_MODELS[action.mode],
        maxFolds: RUN_MODE_COPY[action.mode].folds,
      };
    case "model":
      return {
        ...form,
        runMode: "custom",
        selectedModels: toggled(form.selectedModels, action.model, action.on),
      };
    case "folds":
      return { ...form, runMode: "custom", maxFolds: action.folds };
  }
}

export interface RunDraft {
  form: RunForm;
  seeded: RunForm;
}

export const INITIAL_RUN_DRAFT: RunDraft = { form: INITIAL_RUN_FORM, seeded: INITIAL_RUN_FORM };

export type RunDraftStep =
  | { type: "edit"; action: RunFormAction }
  | { type: "seed"; action: RunFormAction }
  | { type: "submitted" };

export function runDraftReducer(draft: RunDraft, step: RunDraftStep): RunDraft {
  switch (step.type) {
    case "edit":
      return { ...draft, form: runFormReducer(draft.form, step.action) };
    case "seed":
      return {
        form: runFormReducer(draft.form, step.action),
        seeded: runFormReducer(draft.seeded, step.action),
      };
    case "submitted":
      return { ...draft, seeded: draft.form };
  }
}

export function isEdited(draft: RunDraft): boolean {
  return draft.form !== draft.seeded && JSON.stringify(draft.form) !== JSON.stringify(draft.seeded);
}

export function toggled<T>(items: T[], item: T, on: boolean): T[] {
  return on ? [...items, item] : without(items, item);
}

function without<T>(items: T[], item: T): T[] {
  return items.filter((other) => other !== item);
}

function released(form: RunForm, column: string): RunForm {
  return {
    ...form,
    levels: without(form.levels, column),
    selectedDrivers: without(form.selectedDrivers, column),
    weightColumn: form.weightColumn === column ? NONE : form.weightColumn,
  };
}

function seeded(form: RunForm, dataset: DatasetDetail): RunForm {
  const dimensions = dataset.columns.filter((column) => column.role === "dimension");
  const region = dimensions.find((column) =>
    /region|country|market|territory|geo/i.test(column.name),
  );
  const category = dimensions.find(
    (column) => column !== region && /categ|product|segment|sku|brand/i.test(column.name),
  );
  const weight = dataset.columns.find((column) => column.role === "weight");

  const names = new Set(dataset.columns.map((column) => column.name));
  const numericNames = new Set(
    dataset.columns.filter((column) => column.kind === "numeric").map((column) => column.name),
  );
  const saved = dataset.run_defaults;
  const savedLevels = (saved?.group_by ?? []).filter(
    (name) => names.has(name) && name !== dataset.target_column,
  );

  const first = region?.name ?? dimensions[0]?.name;
  const second = [category, ...dimensions].find((column) => column && column.name !== first)?.name;
  return {
    ...form,
    name: `${dataset.name} forecast`,
    frequency: dataset.frequency ?? "monthly",
    horizon: dataset.horizon ?? 6,
    levels:
      savedLevels.length > 0
        ? savedLevels
        : [first, second].filter((name): name is string => Boolean(name)),
    forecastEach: savedLevels.length > 0,
    selectedDrivers: (saved?.drivers ?? []).filter(
      (name) => numericNames.has(name) && name !== dataset.target_column,
    ),
    plannedDrivers: [],
    availabilityDriver: NONE,
    weightColumn: weight?.name ?? NONE,
    targetColumn: dataset.target_column ?? "",
    extraMeasures: [],
    aggregation: savedAggregation(dataset, dataset.target_column),
  };
}

function savedAggregation(
  dataset: DatasetDetail | undefined,
  target: string | null,
): MeasureAggregation {
  const saved = dataset?.run_defaults;
  return saved?.aggregation && saved.target === target
    ? saved.aggregation
    : (dataset?.columns.find((column) => column.name === target)?.suggested_aggregation ?? "sum");
}

export function runSettings(
  form: RunForm,
  grain: string[],
  runnable: ModelKind[],
  available: number,
  llm: LlmRunFields,
): Omit<ForecastBatchPayload, "measures"> {
  return {
    dataset_id: form.datasetId,
    name: form.name.trim() || undefined,
    frequency: form.frequency,
    horizon: form.horizon,
    confidence_level: form.confidence / 100,
    region_column: form.levels[0] ?? null,
    category_column: form.levels[1] ?? null,
    group_by: grain,
    weight_column: form.weightColumn === NONE ? null : form.weightColumn,
    gap_fill: form.gapFill,
    outlier_treatment: form.outlierTreatment,
    max_folds: form.maxFolds,
    max_series: grain.length > 0 ? form.seriesLimit : undefined,
    metric_weights: form.metricFocus === "balanced" ? undefined : METRIC_WEIGHTS[form.metricFocus],
    gbm_max_depth: form.autoTuneGbm ? undefined : form.gbmDepth,
    gbm_learning_rate: form.autoTuneGbm ? undefined : form.gbmLearningRate,
    candidate_models: runnable.length < available ? runnable : undefined,
    driver_columns: form.selectedDrivers.length > 0 ? form.selectedDrivers : undefined,
    known_future_drivers: form.plannedDrivers.length > 0 ? form.plannedDrivers : undefined,
    availability_driver: form.availabilityDriver === NONE ? undefined : form.availabilityDriver,
    prophet_changepoint_prior_scale: form.prophetCps !== 0.05 ? form.prophetCps : undefined,
    outlier_mad_threshold: form.outlierMad !== 6.0 ? form.outlierMad : undefined,
    complexity_penalty_scale: form.penaltyScale !== 1.0 ? form.penaltyScale : undefined,
    ...llm,
  };
}
