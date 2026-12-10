"use client";

import {
  AlertTriangle,
  ArrowUp,
  CalendarDays,
  CheckCircle2,
  ChevronRight,
  Clock,
  Loader2,
  Minus,
  MessageSquareText,
  Plus,
  Sigma,
  TrendingUp,
  X,
} from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { BatchProgress } from "@/components/dashboard/batch-progress";
import { DataQualityPanel } from "@/components/dashboard/data-quality-panel";
import { useActiveForecastProgress } from "@/components/dashboard/forecast-run-watcher";
import { Modal } from "@/components/ui/modal";
import { Button, Field, InlineError, Input } from "@/components/ui/primitives";
import { providerMark } from "@/components/ui/provider-logo";
import { Select, type SelectOption } from "@/components/ui/select";
import {
  useCapabilities,
  useDataset,
  useDatasetDrivers,
  useDatasetProfile,
  useDatasetQuality,
  useDatasets,
  PICKER_LIMIT,
  useCancelForecastRun,
  useCreateForecastPlan,
  useForecastBatch,
  useRetryForecastBatch,
  useStartForecast,
  useStartForecastBatch,
} from "@/hooks/use-dashboard";
import {
  STAGE_LABELS,
  stagesFor,
  useElapsed,
  type ForecastProgress,
} from "@/hooks/use-forecast-progress";
import type { ForecastBatchPayload } from "@/lib/api";
import { errorMessage } from "@/lib/errors";
import { humanizeModel } from "@/lib/format";
import { PROVIDERS, llmRunFields, loadLlmConfig } from "@/lib/llm-config";
import { cn } from "@/lib/utils";
import { useUiStore } from "@/stores/ui-store";
import type {
  DatasetDetail,
  ForecastFrequency,
  GapFill,
  MeasureAggregation,
  ModelCapability,
  ModelKind,
  OutlierTreatment,
} from "@/types/api";

const NONE = "__none__";
const MAX_LEVELS = 4;
const MAX_PLANS = 4;
export const NO_REPEAT = "never";
export const REPEAT_OPTIONS = [
  { value: NO_REPEAT, label: "Not on a schedule" },
  { value: "60", label: "Hourly" },
  { value: "360", label: "Every 6 hours" },
  { value: "1440", label: "Daily" },
  { value: "10080", label: "Weekly" },
  { value: "43200", label: "Every 30 days" },
];

const PLAIN = "__plain__";

const FREQUENCIES: SelectOption<ForecastFrequency>[] = [
  { value: "daily", label: "Daily", hint: "One point per day" },
  { value: "weekly", label: "Weekly", hint: "One point per week" },
  { value: "monthly", label: "Monthly", hint: "One point per month" },
  { value: "quarterly", label: "Quarterly", hint: "One point per quarter" },
];

export const AGGREGATIONS: SelectOption<MeasureAggregation>[] = [
  { value: "sum", label: "Sum", hint: "Totals, units sold, revenue", icon: Sigma },
  { value: "mean", label: "Average", hint: "Rates, prices, utilisation", icon: TrendingUp },
  { value: "median", label: "Median", hint: "Averages with outliers", icon: TrendingUp },
  { value: "last", label: "Last value", hint: "Balances, stock on hand", icon: CalendarDays },
  { value: "min", label: "Minimum", hint: "Floors within the period", icon: Minus },
  { value: "max", label: "Maximum", hint: "Peaks within the period", icon: Minus },
];

const GAP_FILLS: SelectOption<GapFill>[] = [
  { value: "auto", label: "Automatic", hint: "Chosen from the shape of the data" },
  { value: "interpolate", label: "Interpolate", hint: "Draw a line across the hole" },
  { value: "zero", label: "Treat as zero", hint: "Nothing happened that period" },
  { value: "none", label: "Leave gaps", hint: "Forecast the calendar as it arrives" },
];

const OUTLIER_TREATMENTS: SelectOption<OutlierTreatment>[] = [
  { value: "none", label: "Keep as-is", hint: "Spikes stay in the history" },
  { value: "winsorise", label: "Damp extremes", hint: "Pull one-off spikes toward the range" },
];

type MetricFocus = "balanced" | "wmape" | "smape" | "rmse";
type RunMode = "fast" | "balanced" | "thorough" | "custom";

const METRIC_FOCUS: SelectOption<MetricFocus>[] = [
  { value: "balanced", label: "Balanced", hint: "wMAPE 50 · sMAPE 30 · RMSE 20" },
  { value: "wmape", label: "Weighted MAPE", hint: "Favours accuracy on high-volume periods" },
  { value: "smape", label: "Symmetric MAPE", hint: "Treats over- and under-forecasting alike" },
  { value: "rmse", label: "RMSE", hint: "Punishes large misses hardest" },
];

const METRIC_WEIGHTS: Record<Exclude<MetricFocus, "balanced">, Record<string, number>> = {
  wmape: { wmape: 0.7, smape: 0.2, rmse: 0.1 },
  smape: { wmape: 0.2, smape: 0.7, rmse: 0.1 },
  rmse: { wmape: 0.2, smape: 0.1, rmse: 0.7 },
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

const RUN_MODELS: Record<Exclude<RunMode, "custom">, ModelKind[]> = {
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

const RUN_MODE_COPY: Record<Exclude<RunMode, "custom">, { label: string; hint: string; folds: number }> = {
  fast: { label: "Fast", hint: "5 models · 3 checks", folds: 3 },
  balanced: { label: "Balanced", hint: "8 models · 5 checks", folds: 5 },
  thorough: { label: "Thorough", hint: "All models · 8 checks", folds: 8 },
};

const MODEL_NOTES: Partial<Record<ModelKind, string>> = {
  prophet: "slower",
};

const FALLBACK_MODELS: ModelCapability[] = [
  { model: "naive", label: "Naive", available: true, reason: null },
  { model: "seasonal_naive", label: "Seasonal Naive", available: true, reason: null },
  { model: "holt_winters", label: "Holt-Winters", available: true, reason: null },
  { model: "ets", label: "Auto-ETS", available: true, reason: null },
  { model: "theta", label: "Theta", available: true, reason: null },
  { model: "croston", label: "Croston (Intermittent)", available: true, reason: null },
  { model: "sarimax", label: "SARIMAX", available: true, reason: null },
  { model: "prophet", label: "Prophet", available: true, reason: null },
  { model: "gradient_boosting", label: "Gradient Boosting", available: true, reason: null },
  { model: "ensemble", label: "Ensemble", available: true, reason: null },
];

export function ForecastModal() {
  const modal = useUiStore((state) => state.modal);
  const closeModal = useUiStore((state) => state.closeModal);
  const activeRunId = useUiStore((state) => state.activeRunId);
  const activeRunStartedAt = useUiStore((state) => state.activeRunStartedAt);
  const setActiveRun = useUiStore((state) => state.setActiveRun);
  const targetDatasetId = useUiStore((state) => state.modalTargetId);
  const open = modal === "configure-forecast";
  const router = useRouter();
  const pathname = usePathname();

  const { data: datasets } = useDatasets({ limit: PICKER_LIMIT });
  const startMutation = useStartForecast();
  const batchMutation = useStartForecastBatch();
  const planMutation = useCreateForecastPlan();
  const retryBatchMutation = useRetryForecastBatch();
  const [batchId, setBatchId] = useState<string | null>(null);
  const { data: batch } = useForecastBatch(batchId);
  const cancelMutation = useCancelForecastRun();

  const [datasetId, setDatasetId] = useState("");
  const [name, setName] = useState("");
  const [frequency, setFrequency] = useState<ForecastFrequency>("monthly");
  const [horizon, setHorizon] = useState(6);
  const [confidence, setConfidence] = useState(80);
  const [targetColumn, setTargetColumn] = useState("");
  const [extraMeasures, setExtraMeasures] = useState<string[]>([]);
  const [measureAggregations, setMeasureAggregations] = useState<
    Record<string, MeasureAggregation>
  >({});
  const [units, setUnits] = useState<Record<string, string>>({});
  const [levels, setLevels] = useState<string[]>([]);

  const [forecastEach, setForecastEach] = useState(false);
  const [weightColumn, setWeightColumn] = useState(NONE);
  const [aggregation, setAggregation] = useState<MeasureAggregation>("sum");
  const [gapFill, setGapFill] = useState<GapFill>("auto");
  const [outlierTreatment, setOutlierTreatment] = useState<OutlierTreatment>("none");
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [repeatEvery, setRepeatEvery] = useState(NO_REPEAT);
  const [repeatOnNewData, setRepeatOnNewData] = useState(false);

  const [llmProvider, setLlmProvider] = useState<string>(PLAIN);
  const [hasKey, setHasKey] = useState(false);

  useEffect(() => {
    const config = loadLlmConfig();
    const configured = Boolean(config.apiKey.trim());
    setHasKey(configured);
    setLlmProvider(configured ? config.provider : PLAIN);
  }, []);

  const providerLabel =
    PROVIDERS.find((provider) => provider.value === llmProvider)?.label ?? llmProvider;
  const [maxFolds, setMaxFolds] = useState(3);
  const [seriesLimit, setSeriesLimit] = useState(500);
  const [metricFocus, setMetricFocus] = useState<MetricFocus>("balanced");
  const [gbmDepth, setGbmDepth] = useState(3);
  const [autoTuneGbm, setAutoTuneGbm] = useState(true);
  const [gbmLearningRate, setGbmLearningRate] = useState(0.06);
  const [runMode, setRunMode] = useState<RunMode>("fast");
  const { data: capabilities } = useCapabilities();

  const models = useMemo<ModelCapability[]>(
    () => capabilities?.models ?? FALLBACK_MODELS,
    [capabilities],
  );
  const availableModels = useMemo(() => models.filter((m) => m.available), [models]);
  const blockedModels = useMemo(() => models.filter((m) => !m.available), [models]);

  const [selectedModels, setSelectedModels] = useState<ModelKind[]>(RUN_MODELS.fast);

  const seededModels = useRef(false);
  useEffect(() => {
    if (!capabilities || seededModels.current) return;
    seededModels.current = true;
    setSelectedModels(capabilities.models.filter((m) => m.available).map((m) => m.model));
  }, [capabilities]);

  const runnableSelection = useMemo(
    () => selectedModels.filter((m) => availableModels.some((a) => a.model === m)),
    [selectedModels, availableModels],
  );
  const prophetSelected =
    runnableSelection.includes("prophet") &&
    availableModels.some((m) => m.model === "prophet");
  const [selectedDrivers, setSelectedDrivers] = useState<string[]>([]);
  const [plannedDrivers, setPlannedDrivers] = useState<string[]>([]);
  const [availabilityDriver, setAvailabilityDriver] = useState<string>(NONE);
  const [prophetCps, setProphetCps] = useState(0.05);
  const [prophetIw, setProphetIw] = useState(0.8);
  const [outlierMad, setOutlierMad] = useState(6.0);
  const [penaltyScale, setPenaltyScale] = useState(1.0);
  const [error, setError] = useState<string | null>(null);
  const [confirmingCancel, setConfirmingCancel] = useState(false);

  const { data: dataset } = useDataset(datasetId || null);
  const { data: profile } = useDatasetProfile(datasetId || null);
  const { data: published } = useDatasetDrivers(datasetId || null);

  const maxSeries = profile?.max_series;
  const effectiveSeriesLimit = Math.min(seriesLimit, maxSeries ?? seriesLimit);

  const quality = useDatasetQuality(datasetId || null, {
    time_column: dataset?.time_column ?? null,
    target_column: targetColumn || null,
    frequency,
    aggregation,
    gap_fill: gapFill,
    group_by: levels,
    max_series: effectiveSeriesLimit,
  });

  const progress = useActiveForecastProgress();

  const seeded = useRef(false);

  useEffect(() => {
    if (!open) {
      seeded.current = false;
      return;
    }
    if (seeded.current) return;

    if (targetDatasetId) {
      setDatasetId(targetDatasetId);
      seeded.current = true;
      return;
    }
    if (datasetId) {
      seeded.current = true;
      return;
    }
    const first = datasets?.rows[0];
    if (first) {
      setDatasetId(first.id);
      seeded.current = true;
    }
  }, [open, targetDatasetId, datasets, datasetId]);

  useEffect(() => {
    if (!dataset) return;
    setName(`${dataset.name} forecast`);
    setFrequency(dataset.frequency ?? "monthly");
    setHorizon(dataset.horizon ?? 6);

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
    const savedLevels = (saved?.group_by ?? [])
      .filter((name) => names.has(name) && name !== dataset.target_column)
      .slice(0, MAX_LEVELS);

    const first = region?.name ?? dimensions[0]?.name;
    const second = [category, ...dimensions].find((column) => column && column.name !== first)?.name;
    setLevels(
      savedLevels.length > 0
        ? savedLevels
        : [first, second].filter((name): name is string => Boolean(name)),
    );
    setForecastEach(savedLevels.length > 0);
    setSelectedDrivers(
      (saved?.drivers ?? []).filter(
        (name) => numericNames.has(name) && name !== dataset.target_column,
      ),
    );
    setPlannedDrivers([]);
    setAvailabilityDriver(NONE);
    setWeightColumn(weight?.name ?? NONE);
    setTargetColumn(dataset.target_column ?? "");
    setExtraMeasures([]);
    setAggregation(savedAggregation(dataset, dataset.target_column));
  }, [dataset]);

  function chooseTarget(next: string) {
    setTargetColumn(next);
    setExtraMeasures((current) => current.filter((name) => name !== next));
    setAggregation(savedAggregation(dataset, next));
    setLevels((current) => current.filter((name) => name !== next));
    setSelectedDrivers((drivers) => drivers.filter((name) => name !== next));
    setWeightColumn((weight) => (weight === next ? NONE : weight));
  }

  function toggleMeasure(name: string) {
    if (extraMeasures.includes(name)) {
      setExtraMeasures(extraMeasures.filter((item) => item !== name));
      return;
    }
    setExtraMeasures([...extraMeasures, name]);
    setMeasureAggregations((current) => ({
      ...current,
      [name]: current[name] ?? savedAggregation(dataset, name),
    }));
    setLevels((current) => current.filter((item) => item !== name));
    setSelectedDrivers((drivers) => drivers.filter((item) => item !== name));
    setWeightColumn((weight) => (weight === name ? NONE : weight));
  }

  function setLevel(index: number, next: string) {
    setLevels((current) =>
      next === NONE
        ? current.filter((_, position) => position !== index)
        : current.map((name, position) => (position === index ? next : name)),
    );
  }

  function raiseLevel(index: number) {
    setLevels((current) => [
      ...current.slice(0, index - 1),
      ...current.slice(index, index + 1),
      ...current.slice(index - 1, index),
      ...current.slice(index + 1),
    ]);
  }

  useEffect(() => {
    if (profile?.max_series) setSeriesLimit(profile.max_series);
  }, [profile?.dataset_id, profile?.max_series]);

  useEffect(() => {
    if (!open) {
      setError(null);
      startMutation.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  useEffect(() => {
    setConfirmingCancel(false);
  }, [activeRunId, open]);

  function handleRun() {
    if (!datasetId) {
      setError("Choose a dataset to forecast.");
      return;
    }
    if (runnableSelection.length === 0) {
      setError(
        selectedModels.length === 0
          ? "Tick at least one candidate algorithm — there is nothing to backtest."
          : `${selectedModels.map(humanizeModel).join(", ")} ${
              selectedModels.length === 1 ? "is" : "are"
            } not available on this server. Tick one of the others to run a backtest.`,
      );
      return;
    }
    if (refused) {
      setError(grouping?.message ?? "This grouping makes more series than a run can forecast.");
      return;
    }
    if (quality.data?.blocked) {
      setError(
        quality.data.issues.find((issue) => issue.severity === "severe")?.remedy ??
          "Fix the data problems listed above before running a forecast.",
      );
      return;
    }
    setError(null);

    const metricWeights = metricFocus === "balanced" ? undefined : METRIC_WEIGHTS[metricFocus];

    const settings: Omit<ForecastBatchPayload, "measures"> = {
      dataset_id: datasetId,
      name: name.trim() || undefined,
      frequency,
      horizon,
      confidence_level: confidence / 100,
      region_column: levels[0] ?? null,
      category_column: levels[1] ?? null,
      group_by: grain,
      weight_column: weightColumn === NONE ? null : weightColumn,
      gap_fill: gapFill,
      outlier_treatment: outlierTreatment,
      max_folds: maxFolds,
      max_series: grain.length > 0 ? seriesLimit : undefined,
      metric_weights: metricWeights,
      gbm_max_depth: autoTuneGbm ? undefined : gbmDepth,
      gbm_learning_rate: autoTuneGbm ? undefined : gbmLearningRate,
      candidate_models:
        runnableSelection.length < availableModels.length ? runnableSelection : undefined,
      driver_columns: selectedDrivers.length > 0 ? selectedDrivers : undefined,
      known_future_drivers: plannedDrivers.length > 0 ? plannedDrivers : undefined,
      availability_driver: availabilityDriver === NONE ? undefined : availabilityDriver,
      prophet_changepoint_prior_scale: prophetCps !== 0.05 ? prophetCps : undefined,
      prophet_interval_width: prophetIw !== 0.8 ? prophetIw : undefined,
      outlier_mad_threshold: outlierMad !== 6.0 ? outlierMad : undefined,
      complexity_penalty_scale: penaltyScale !== 1.0 ? penaltyScale : undefined,

      ...(llmProvider === PLAIN
        ? llmRunFields({ ...loadLlmConfig(), apiKey: "" })
        : llmRunFields({ ...loadLlmConfig(), provider: llmProvider })),
    };

    if (batchMeasures.length > 1) {
      batchMutation.mutate(
        {
          ...settings,
          measures: batchMeasures.map((measure) => ({
            target_column: measure,
            aggregation: measure === targetColumn ? aggregation : measureAggregations[measure],
            unit: units[measure]?.trim() || undefined,
          })),
        },
        {
          onSuccess: (started) => setBatchId(started.id),
          onError: (mutationError) => setError(errorMessage(mutationError)),
        },
      );
      return;
    }

    const run = { ...settings, target_column: targetColumn || null, aggregation };
    if (repeating) {
      planMutation.mutate(
        {
          name: name.trim() || `${dataset?.name ?? "Forecast"} · ${targetColumn || "target"}`,
          run,
          interval_minutes: repeatEvery === NO_REPEAT ? null : Number(repeatEvery),
          on_new_data: repeatOnNewData,
        },
        {
          onSuccess: (plan) => setActiveRun(plan.runs[0]?.id ?? null),
          onError: (mutationError) => setError(errorMessage(mutationError)),
        },
      );
      return;
    }

    startMutation.mutate(run, {
      onSuccess: (started) => setActiveRun(started.id),
      onError: (mutationError) => setError(errorMessage(mutationError)),
    });
  }

  function handleRetryBatch() {
    if (batchId) retryBatchMutation.mutate(batchId);
  }

  function handleClearBatch() {
    setBatchId(null);
    setError(null);
  }

  function applyRunMode(mode: Exclude<RunMode, "custom">) {
    setRunMode(mode);
    setSelectedModels(RUN_MODELS[mode]);
    setMaxFolds(RUN_MODE_COPY[mode].folds);
  }

  function handleClose() {
    if (progress.status === "completed" || progress.status === "failed") {
      setActiveRun(null);
    }
    if (batch && batch.state !== "running") setBatchId(null);
    closeModal();
  }

  function handleClearPreviousRun() {
    setActiveRun(null);
    setError(null);
  }

  function handleViewForecast() {
    setActiveRun(null);
    closeModal();
    if (pathname !== "/dashboard") router.push("/dashboard");
  }

  function handleCancelRun() {
    if (!activeRunId) return;
    cancelMutation.mutate(activeRunId);
    setConfirmingCancel(false);
  }

  const savedKeys = dataset?.run_defaults?.group_by ?? [];
  const dimensions =
    dataset?.columns.filter(
      (column) => column.role === "dimension" || savedKeys.includes(column.name),
    ) ?? [];
  const numerics = dataset?.columns.filter((column) => column.kind === "numeric") ?? [];
  const plans = published?.filter((driver) => driver.kind === "known_future") ?? [];
  const availabilityOptions: SelectOption[] = [
    { value: NONE, label: "Not recorded", hint: "Every period counts as demand" },
    ...(published ?? [])
      .filter((driver) => driver.kind === "availability")
      .map((driver) => ({
        value: driver.name,
        label: driver.name,
        hint: `${driver.series} series, through ${driver.last_date}`,
      })),
  ];
  const blocked = quality.data?.blocked ?? false;

  const splits = levels;
  const grain = forecastEach ? splits : [];
  const measures = numerics.filter((column) => column.name !== dataset?.time_column);
  const grouping = quality.data?.grouping ?? null;
  const refused = forecastEach && grouping?.admission === "refuse";
  const batchMeasures = targetColumn ? [targetColumn, ...extraMeasures] : [];
  const repeating =
    batchMeasures.length <= 1 && (repeatEvery !== NO_REPEAT || repeatOnNewData);
  const nextLevel = dimensions.find(
    (column) => !batchMeasures.includes(column.name) && !levels.includes(column.name),
  );

  const grainSize =
    grouping?.series_count ??
    splits.reduce((product, column) => {
      const distinct = dimensions.find((c) => c.name === column)?.distinct_count ?? 0;
      return distinct > 0 ? product * distinct : product;
    }, 1);
  const ownModels = grouping?.own_models ?? Math.min(grainSize, effectiveSeriesLimit - 1);
  const pooledSeries = grouping?.pooled_series ?? Math.max(0, grainSize - ownModels);

  return (
    <Modal
      open={open}
      onClose={handleClose}
      title="Run Forecast"
      description="Fits every eligible candidate model, backtests them, and selects a winner."
      size="md"
      busy={startMutation.isPending || batchMutation.isPending || planMutation.isPending}
      busyHint="The run is being started. This closes as soon as it has an id."
      footer={
        batchId ? (
          <>
            <Button variant="ghost" onClick={handleClearBatch}>
              Run another
            </Button>
            {batch && batch.counts.failed > 0 && batch.counts.active === 0 ? (
              <Button
                variant="secondary"
                onClick={handleRetryBatch}
                loading={retryBatchMutation.isPending}
              >
                Retry failed
              </Button>
            ) : null}
            <Button variant="primary" onClick={handleClose}>
              {batch?.state === "running" ? "Run in background" : "Close"}
            </Button>
          </>
        ) : activeRunId && progress.status === "completed" ? (
          <>
            <Button variant="ghost" onClick={handleClearPreviousRun}>
              Run another
            </Button>
            <Button variant="primary" onClick={handleViewForecast}>
              View forecast
            </Button>
          </>
        ) : activeRunId && progress.status === "failed" ? (
          <>
            <Button variant="ghost" onClick={handleClose}>
              Close
            </Button>
            <Button variant="primary" onClick={handleClearPreviousRun}>
              Try again
            </Button>
          </>
        ) : activeRunId ? (
          confirmingCancel ? (
            <>
              <Button variant="ghost" onClick={() => setConfirmingCancel(false)}>
                Keep running
              </Button>
              <Button
                variant="danger"
                onClick={handleCancelRun}
                loading={cancelMutation.isPending}
                autoFocus
              >
                Yes, cancel it
              </Button>
            </>
          ) : (
            <>
              <Button variant="danger" onClick={() => setConfirmingCancel(true)}>
                Cancel forecast
              </Button>
              <Button variant="secondary" onClick={handleClose}>
                Run in background
              </Button>
            </>
          )
        ) : (
          <>
            <Button variant="ghost" onClick={handleClose}>
              Cancel
            </Button>
            <Button
              variant="primary"
              onClick={handleRun}
              loading={
                startMutation.isPending || batchMutation.isPending || planMutation.isPending
              }
              disabled={blocked || refused}
              title={
                blocked
                  ? "Resolve the data problems listed in the panel first"
                  : refused
                    ? grouping?.message
                    : undefined
              }
            >
              {batchMeasures.length > 1
                ? `Run ${batchMeasures.length} forecasts`
                : repeating
                  ? "Run and repeat"
                  : "Run Forecast"}
            </Button>
          </>
        )
      }
    >
      {batchId ? (
        <BatchProgress batch={batch} />
      ) : activeRunId ? (
        <div className="space-y-3">
          {confirmingCancel ? (
            <div
              role="alertdialog"
              aria-label="Confirm cancelling this forecast"
              className="flex items-start gap-2.5 rounded-card border border-negative-border bg-negative-soft px-3 py-2.5"
            >
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-negative" aria-hidden />
              <div className="min-w-0">
                <p className="text-meta font-medium text-negative">Cancel this forecast?</p>
                <p className="mt-0.5 text-caption text-text-secondary">
                  Models already fitted for this run are discarded, and the dashboard keeps
                  showing the previous run.
                </p>
              </div>
            </div>
          ) : null}
          <ProgressPanel
            progress={progress}
            grouped={grain.length > 0}
            startedAt={activeRunStartedAt}
          />
        </div>
      ) : (
        <div className="space-y-4">
          <Field label="Dataset" required>
            <Select
              value={datasetId}
              onChange={setDatasetId}
              placeholder="Select a dataset…"
              options={(datasets?.rows ?? []).map((item) => ({
                value: item.id,
                label: item.name,
                hint: `${item.row_count.toLocaleString()} rows · ${item.column_count} columns`,
              }))}
            />
          </Field>

          <Field label="Run name">
            <Input value={name} onChange={(event) => setName(event.target.value)} />
          </Field>

          <Section title="What to forecast">
            <div className="mb-3">
              <Field label="Measure" hint="Any numeric column in this dataset" required>
                <Select
                  value={targetColumn}
                  onChange={chooseTarget}
                  placeholder="Select a measure…"
                  options={measures.map((column) => ({
                    value: column.name,
                    label: column.name,
                    hint:
                      column.name === dataset?.target_column
                        ? "The dataset's usual target"
                        : undefined,
                  }))}
                />
              </Field>
              {measures.length > 1 ? (
                <div className="mt-2">
                  <p className="mb-1.5 text-caption text-text-muted">
                    Also forecast, with the same grouping and horizon — one run each, under one
                    batch:
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {measures
                      .filter((column) => column.name !== targetColumn)
                      .map((column) => {
                        const chosen = extraMeasures.includes(column.name);
                        return (
                          <button
                            key={column.name}
                            type="button"
                            aria-pressed={chosen}
                            onClick={() => toggleMeasure(column.name)}
                            className={cn(
                              "rounded-button border px-2 py-1 text-caption transition-colors",
                              chosen
                                ? "border-accent bg-accent-soft text-accent"
                                : "border-border text-text-secondary hover:border-border-strong",
                            )}
                          >
                            {column.name}
                          </button>
                        );
                      })}
                  </div>
                </div>
              ) : null}
              {batchMeasures.length > 1 ? (
                <table className="mt-3 w-full text-caption">
                  <thead>
                    <tr className="text-left text-text-muted">
                      <th className="py-1 font-medium">Measure</th>
                      <th className="py-1 font-medium">Repeated dates</th>
                      <th className="py-1 font-medium">Unit</th>
                    </tr>
                  </thead>
                  <tbody>
                    {batchMeasures.map((measure) => (
                      <tr key={measure} className="border-t border-border">
                        <td className="py-1.5 pr-2 text-meta text-text-primary">{measure}</td>
                        <td className="py-1.5 pr-2">
                          <Select
                            value={
                              measure === targetColumn
                                ? aggregation
                                : (measureAggregations[measure] ?? "sum")
                            }
                            onChange={(next) =>
                              measure === targetColumn
                                ? setAggregation(next)
                                : setMeasureAggregations((current) => ({
                                    ...current,
                                    [measure]: next,
                                  }))
                            }
                            options={AGGREGATIONS}
                          />
                        </td>
                        <td className="py-1.5">
                          <Input
                            value={units[measure] ?? ""}
                            onChange={(event) =>
                              setUnits((current) => ({ ...current, [measure]: event.target.value }))
                            }
                            placeholder="USD, units…"
                            maxLength={40}
                            aria-label={`Unit for ${measure}`}
                          />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : null}
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <Field label="Time step" hint="How often the data is recorded" required>
                <Select value={frequency} onChange={setFrequency} options={FREQUENCIES} />
              </Field>

              <Field label="How far ahead" hint="How many periods to forecast" required>
                <Input
                  type="number"
                  min={1}
                  max={365}
                  value={horizon}
                  onChange={(event) => setHorizon(Number(event.target.value) || 1)}
                />
              </Field>

              <Field label="Confidence" hint="How often the real number should land inside the range">
                <Input
                  type="number"
                  min={51}
                  max={99}
                  value={confidence}
                  onChange={(event) => setConfidence(Number(event.target.value) || 80)}
                />
              </Field>
            </div>
          </Section>

          <Section
            title="Break it down"
            note={splits.length === 0 ? "Optional" : splits.join(" · ")}
          >
            <p className="mb-1.5 text-caption text-text-muted">
              Region, store, channel — one slice per value, each level within the one above.
            </p>
            <ol className="space-y-2" aria-label="Grouping levels, outermost first">
              {levels.map((level, index) => (
                <li key={`${index}-${level}`} className="flex items-end gap-2">
                  <div className="min-w-0 flex-1">
                    <Field
                      label={index === 0 ? "Split by" : `Level ${index + 1}, within the one above`}
                    >
                      <DimensionSelect
                        value={level}
                        onChange={(next) => setLevel(index, next)}
                        options={dimensions
                          .map((column) => column.name)
                          .filter(
                            (name) =>
                              name === level ||
                              (!batchMeasures.includes(name) && !levels.includes(name)),
                          )}
                      />
                    </Field>
                  </div>
                  {index > 0 ? (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => raiseLevel(index)}
                      aria-label={`Move ${level} up a level`}
                    >
                      <ArrowUp className="h-3.5 w-3.5" aria-hidden />
                    </Button>
                  ) : null}
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => setLevel(index, NONE)}
                    aria-label={`Remove ${level}`}
                  >
                    <X className="h-3.5 w-3.5" aria-hidden />
                  </Button>
                </li>
              ))}
            </ol>
            {levels.length < MAX_LEVELS && nextLevel ? (
              <Button
                size="sm"
                variant="ghost"
                className="mt-2"
                onClick={() => setLevels([...levels, nextLevel.name])}
              >
                <Plus className="h-3.5 w-3.5" aria-hidden />
                {levels.length === 0 ? "Split by a column" : "Add a level"}
              </Button>
            ) : null}
            <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-3">
              <Field label="Weight by" hint="Make bigger periods count for more">
                <DimensionSelect
                  value={weightColumn}
                  onChange={setWeightColumn}
                  options={numerics
                    .map((column) => column.name)
                    .filter((name) => !batchMeasures.includes(name))}
                />
              </Field>
            </div>

            {splits.length > 0 ? (
              <label className="mt-3 flex cursor-pointer items-start gap-2.5 rounded-button border border-border bg-surface-muted p-3">
                <input
                  type="checkbox"
                  checked={forecastEach}
                  onChange={(event) => setForecastEach(event.target.checked)}
                  className="mt-0.5 h-4 w-4 shrink-0 accent-[var(--accent)]"
                />
                <span className="min-w-0">
                  <span className="block text-meta font-medium text-text-primary">
                    Forecast each one separately
                  </span>
                  <span className="mt-0.5 block text-caption text-text-muted">
                    {forecastEach ? (
                      pooledSeries > 0 ? (
                        <>
                          {grouping ? "" : "About "}
                          {grainSize.toLocaleString()} combinations of {splits.join(", then ")},
                          limited to {effectiveSeriesLimit.toLocaleString()}. The largest{" "}
                          {ownModels.toLocaleString()} each get their own model; the other{" "}
                          {pooledSeries.toLocaleString()} are pooled into “Others”, so the total
                          stays whole.
                        </>
                      ) : (
                        <>
                          {grouping ? "" : "About "}
                          {grainSize.toLocaleString()} combinations of {splits.join(", then ")},
                          each with its own model, reconciled so the levels still add up. They
                          appear under Series.
                        </>
                      )
                    ) : (
                      <>
                        Off, {splits.length > 2 ? "only the first two splits are" : "the splits are"}{" "}
                        charts and one model covers the total. On, every combination is forecast
                        in its own right and gets a line under Series.
                      </>
                    )}
                    {forecastEach && grouping && grouping.admission !== "inline" ? (
                      <span
                        className={cn(
                          "mt-1 block",
                          grouping.admission === "refuse" ? "text-negative" : "text-warning",
                        )}
                      >
                        {grouping.message}
                      </span>
                    ) : null}
                  </span>
                </span>
              </label>
            ) : null}
          </Section>

          <Section title="How to read the data">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <Field label="Repeated dates" hint="How to combine rows that share a date">
                <Select value={aggregation} onChange={setAggregation} options={AGGREGATIONS} />
              </Field>

              <Field label="Missing periods" hint="Keeps the calendar regular">
                <Select value={gapFill} onChange={setGapFill} options={GAP_FILLS} />
              </Field>

              <Field label="Outliers" hint="Handles one-off spikes">
                <Select
                  value={outlierTreatment}
                  onChange={setOutlierTreatment}
                  options={OUTLIER_TREATMENTS}
                />
              </Field>
            </div>

            {datasetId ? (
              dataset && !dataset.time_column ? (
                <p className="mt-3 rounded-card border border-border bg-surface-muted px-3 py-2 text-caption text-text-secondary">
                  Pick a time column and a target for this dataset to see a quality check before you
                  run.
                </p>
              ) : (
                <div className="mt-3">
                  <DataQualityPanel
                    report={quality.data}
                    isLoading={quality.isLoading}
                    error={quality.error}
                  />
                </div>
              )
            ) : null}
          </Section>

          <Section
            title="Candidate algorithms"
            note={runMode === "custom" ? `${runnableSelection.length} of ${availableModels.length} selected` : `${RUN_MODE_COPY[runMode].label} mode`}
          >
            <div className="mb-3 grid grid-cols-1 gap-2 sm:grid-cols-3">
              {(Object.keys(RUN_MODE_COPY) as Array<Exclude<RunMode, "custom">>).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  onClick={() => applyRunMode(mode)}
                  aria-pressed={runMode === mode}
                  className={cn(
                    "min-h-12 border px-3 py-2 text-left transition-colors",
                    runMode === mode
                      ? "border-accent-border bg-accent-soft text-text-primary"
                      : "border-border bg-surface text-text-secondary hover:bg-surface-muted",
                  )}
                >
                  <span className="block text-meta font-semibold">{RUN_MODE_COPY[mode].label}{mode === "fast" ? " · Recommended" : ""}</span>
                  <span className="mt-0.5 block text-caption text-text-muted">{RUN_MODE_COPY[mode].hint}</span>
                </button>
              ))}
            </div>
            <p className="mb-2 text-caption text-text-muted">
              The engine still removes algorithms that do not fit the series shape. Change any tick to create a custom run.
            </p>
            <div className="grid grid-cols-2 gap-x-4 sm:grid-cols-3">
              {models.map((m) => (
                <CheckRow
                  key={m.model}
                  label={m.label}
                  checked={m.available && selectedModels.includes(m.model)}
                  disabled={!m.available}
                  hint={m.reason ?? undefined}
                  note={m.available ? MODEL_NOTES[m.model] : undefined}
                  onChange={(next) => {
                    setRunMode("custom");
                    setSelectedModels(
                      next
                        ? [...selectedModels, m.model]
                        : selectedModels.filter((val) => val !== m.model),
                    );
                  }}
                />
              ))}
            </div>
            {blockedModels.length > 0 ? (
              <p className="mt-2 flex items-start gap-1.5 text-caption text-text-muted">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
                <span>
                  {blockedModels.map((m) => m.label).join(", ")}{" "}
                  {blockedModels.length === 1 ? "is" : "are"} not available on this server and
                  cannot be selected. The remaining {availableModels.length} still compete for
                  the forecast.
                </span>
              </p>
            ) : null}
          </Section>

          {numerics.length > 0 && (
            <Section title="Leading drivers" note="Optional">
              <p className="mb-1.5 text-caption text-text-muted">
                Numeric columns to test as leading indicators for SARIMAX and gradient boosting.
              </p>
              <div className="grid grid-cols-2 gap-x-4 sm:grid-cols-3">
                {numerics
                  .filter((col) => !batchMeasures.includes(col.name))
                  .map((col) => (
                    <CheckRow
                      key={col.name}
                      label={col.name}
                      checked={selectedDrivers.includes(col.name)}
                      onChange={(next) =>
                        setSelectedDrivers(
                          next
                            ? [...selectedDrivers, col.name]
                            : selectedDrivers.filter((n) => n !== col.name),
                        )
                      }
                    />
                  ))}
              </div>
            </Section>
          )}

          {(plans.length > 0 || availabilityOptions.length > 1) && (
            <Section title="Published plans" note="Optional">
              <p className="mb-1.5 text-caption text-text-muted">
                Prices, promotions and calendars published to this dataset. Each backtest reads
                them as they stood when it was issued, and the run reports its score without
                them too.
              </p>
              {plans.length > 0 && (
                <div className="grid grid-cols-2 gap-x-4 sm:grid-cols-3">
                  {plans.map((plan) => {
                    const checked = plannedDrivers.includes(plan.name);
                    return (
                      <CheckRow
                        key={plan.name}
                        label={plan.name}
                        hint={`${plan.versions} version(s) from ${plan.sources.join(", ")}`}
                        checked={checked}
                        disabled={!checked && plannedDrivers.length >= MAX_PLANS}
                        onChange={(next) =>
                          setPlannedDrivers(
                            next
                              ? [...plannedDrivers, plan.name]
                              : plannedDrivers.filter((n) => n !== plan.name),
                          )
                        }
                      />
                    );
                  })}
                </div>
              )}
              {availabilityOptions.length > 1 && (
                <div className="mt-2 max-w-sm">
                  <Field
                    label="Stock availability"
                    hint="Periods below 90% in stock are read as a floor on demand and not scored."
                  >
                    <Select
                      value={availabilityDriver}
                      onChange={setAvailabilityDriver}
                      options={availabilityOptions}
                    />
                  </Field>
                </div>
              )}
            </Section>
          )}

          <Section title="Repeat" note={repeating ? "Saved as a plan" : "Optional"}>
            {batchMeasures.length > 1 ? (
              <p className="text-caption text-text-muted">
                A plan repeats one measure. Forecast a single measure to save one.
              </p>
            ) : (
              <>
                <p className="mb-2 text-caption text-text-muted">
                  Keep these settings and forecast again on a schedule, whenever the dataset gets
                  new data, or both. Each forecast is scored once actuals cover its periods, and
                  failures or drift raise an alert under Monitoring.
                </p>
                <div className="grid grid-cols-1 items-end gap-3 sm:grid-cols-2">
                  <Field label="On a schedule">
                    <Select value={repeatEvery} onChange={setRepeatEvery} options={REPEAT_OPTIONS} />
                  </Field>
                  <label className="flex min-h-9 cursor-pointer items-center gap-2.5 text-meta text-text-primary">
                    <input
                      type="checkbox"
                      checked={repeatOnNewData}
                      onChange={(event) => setRepeatOnNewData(event.target.checked)}
                      className="h-4 w-4 shrink-0 accent-[var(--accent)]"
                    />
                    When this dataset gets new data
                  </label>
                </div>
              </>
            )}
          </Section>

          <div className="border-t border-border pt-3">
            <button
              type="button"
              onClick={() => setShowAdvanced(!showAdvanced)}
              aria-expanded={showAdvanced}
              aria-controls="advanced-model-settings"
              className="flex min-h-11 items-center gap-1.5 rounded-button text-caption font-medium text-text-secondary transition-colors duration-fast hover:text-text-primary fine:min-h-8"
            >
              <ChevronRight
                className={cn(
                  "h-3.5 w-3.5 transition-transform duration-fast",
                  showAdvanced && "rotate-90",
                )}
                aria-hidden
              />
              Advanced settings & Hyperparameters
            </button>

            {showAdvanced ? (
              <div
                id="advanced-model-settings"
                className="mt-3 grid grid-cols-1 gap-3 rounded-card border border-border bg-surface-muted/40 p-3 sm:grid-cols-2"
              >
                <Field label="How many tests" hint="Times to check the method on past periods">
                  <Input
                    type="number"
                    min={1}
                    max={10}
                    value={maxFolds}
                    onChange={(e) => {
                      setRunMode("custom");
                      setMaxFolds(Number(e.target.value) || 5);
                    }}
                  />
                </Field>

                <Field label="What matters most" hint="Which kind of mistake to avoid">
                  <Select value={metricFocus} onChange={setMetricFocus} options={METRIC_FOCUS} />
                </Field>

                <div className="sm:col-span-2">
                  <CheckRow
                    label="Automatically tune gradient boosting"
                    checked={autoTuneGbm}
                    onChange={setAutoTuneGbm}
                    hint="Compare depth and learning rate on earlier periods. Turn off to set them yourself."
                  />
                </div>
                <Field label="Model complexity" hint="Gradient boosting only — deeper finds more, and overfits sooner">
                  <Input
                    type="number"
                    disabled={autoTuneGbm}
                    min={1}
                    max={10}
                    value={gbmDepth}
                    onChange={(e) => setGbmDepth(Number(e.target.value) || 3)}
                  />
                </Field>

                <Field label="Learning rate" hint="Smaller steps learn more gradually (0.001–1)">
                  <Input
                    type="number"
                    min={0.001}
                    max={1}
                    step={0.001}
                    disabled={autoTuneGbm}
                    value={gbmLearningRate}
                    onChange={(e) => setGbmLearningRate(Number(e.target.value) || 0.06)}
                  />
                </Field>

                {prophetSelected ? (
                  <>
                    <Field
                      label="Prophet prior scale"
                      hint="Changepoint prior scale (0.001 - 1.0)"
                    >
                      <Input
                        type="number"
                        step="0.01"
                        min={0.001}
                        max={1.0}
                        value={prophetCps}
                        onChange={(e) => setProphetCps(Number(e.target.value) || 0.05)}
                      />
                    </Field>

                    <Field
                      label="Prophet interval width"
                      hint="Uncertainty interval (0.50 - 0.99)"
                    >
                      <Input
                        type="number"
                        step="0.05"
                        min={0.5}
                        max={0.99}
                        value={prophetIw}
                        onChange={(e) => setProphetIw(Number(e.target.value) || 0.8)}
                      />
                    </Field>
                  </>
                ) : null}

                <Field label="Outlier MAD threshold" hint="Multiples of median absolute deviation (1 - 20)">
                  <Input
                    type="number"
                    step="0.5"
                    min={1}
                    max={20}
                    value={outlierMad}
                    onChange={(e) => setOutlierMad(Number(e.target.value) || 6.0)}
                  />
                </Field>

                <Field label="Complexity penalty multiplier" hint="Scale algorithm complexity penalties (0 - 5)">
                  <Input
                    type="number"
                    step="0.1"
                    min={0}
                    max={5}
                    value={penaltyScale}
                    onChange={(e) => setPenaltyScale(Number(e.target.value) || 1.0)}
                  />
                </Field>

                {grain.length > 0 ? (
                  <Field
                    label="Series limit"
                    hint={`1 to ${(maxSeries ?? 500).toLocaleString()}; overflow is pooled`}
                  >
                    <Input
                      type="number"
                      min={1}
                      max={maxSeries ?? 500}
                      value={seriesLimit}
                      onChange={(event) => {
                        const next = Number(event.target.value) || 1;
                        setSeriesLimit(Math.max(1, Math.min(maxSeries ?? 500, next)));
                      }}
                    />
                  </Field>
                ) : null}
              </div>
            ) : null}
          </div>

          <div className="rounded-card border border-border bg-surface-muted p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="min-w-0">
                <p className="text-meta font-medium text-text-primary">Wording of the insights</p>
                <p className="mt-0.5 text-caption text-text-muted">
                  Every number is computed here. A provider only says them in better English.
                </p>
              </div>
              <div className="w-full sm:w-[220px]">
                <Select
                  label="Insight provider"
                  value={llmProvider}
                  onChange={setLlmProvider}
                  options={[
                    { value: PLAIN, label: "The platform's own words", icon: MessageSquareText },
                    ...PROVIDERS.map((provider) => ({
                      value: provider.value,
                      label: provider.label,
                      hint: provider.hint,
                      icon: providerMark(provider.value),
                      iconKeepsColour: true,
                    })),
                  ]}
                  menuClassName="min-w-[16rem]"
                />
              </div>
            </div>

            {llmProvider !== PLAIN && !hasKey ? (
              <p className="mt-2 text-caption text-warning">
                No API key saved for {providerLabel}. The run will use the platform&apos;s wording
                until you add one in Settings.
              </p>
            ) : null}
          </div>

          <InlineError message={error ?? undefined} />
        </div>
      )}
    </Modal>
  );
}

function CheckRow({
  label,
  checked,
  onChange,
  disabled = false,
  hint,
  note,
}: {
  label: string;
  checked: boolean;
  onChange: (next: boolean) => void;
  disabled?: boolean;
  hint?: string;
  note?: string;
}) {
  return (
    <label
      title={hint}
      className={cn(
        "flex min-w-0 items-center gap-2 rounded-button py-1.5 pl-1.5 pr-2",
        "text-caption transition-colors duration-fast",
        disabled
          ? "cursor-not-allowed text-text-muted/60"
          : "cursor-pointer hover:bg-surface-muted",
        !disabled && (checked ? "font-medium text-text-primary" : "text-text-muted"),
      )}
    >
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        aria-describedby={hint ? `${label}-unavailable` : undefined}
        onChange={(event) => onChange(event.target.checked)}
        className="h-3.5 w-3.5 shrink-0 accent-[var(--accent)] disabled:cursor-not-allowed"
      />
      <span className={cn("truncate", disabled && "line-through decoration-1")}>{label}</span>
      {note ? (
        <span className="shrink-0 text-caption font-normal text-text-muted">({note})</span>
      ) : null}
      {hint ? (
        <span id={`${label}-unavailable`} className="sr-only">
          {hint}
        </span>
      ) : null}
    </label>
  );
}

function Section({
  title,
  note,
  children,
}: {
  title: string;
  note?: string;
  children: ReactNode;
}) {
  return (
    <section className="border-t border-border pt-3">
      <div className="mb-2.5 flex items-baseline gap-2">
        <h3 className="eyebrow">{title}</h3>
        {note ? <span className="text-caption text-text-muted">{note}</span> : null}
      </div>
      {children}
    </section>
  );
}

function savedAggregation(
  dataset: DatasetDetail | undefined,
  target: string | null,
): MeasureAggregation {
  const saved = dataset?.run_defaults;
  return saved?.aggregation && saved.target === target
    ? saved.aggregation
    : suggestAggregation(target);
}

function suggestAggregation(target: string | null): MeasureAggregation {
  if (!target) return "sum";
  if (/rate|ratio|pct|percent|price|avg|average|score|index|margin|temp/i.test(target)) {
    return "mean";
  }
  if (/balance|stock|inventory|level|headcount|on_hand/i.test(target)) return "last";
  return "sum";
}

function DimensionSelect({
  value,
  onChange,
  options,
}: {
  value: string;
  onChange: (next: string) => void;
  options: string[];
}) {
  return (
    <Select
      value={value}
      onChange={onChange}
      options={[
        { value: NONE, label: "None" },
        ...options.map((name) => ({ value: name, label: name })),
      ]}
    />
  );
}

function ProgressPanel({
  progress,
  grouped,
  startedAt,
}: {
  progress: ForecastProgress;
  grouped: boolean;
  startedAt: number | null;
}) {
  const percent = Math.round(progress.progress * 100);
  const failed = progress.status === "failed";
  const done = progress.status === "completed";

  const stages = stagesFor(grouped, progress.hasQueued);
  const currentIndex = stages.indexOf(progress.stage);
  const elapsed = useElapsed(startedAt, !done && !failed);
  const waiting = progress.queueAhead !== null;

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2.5">
        {done ? (
          <CheckCircle2 className="h-5 w-5 text-positive" aria-hidden />
        ) : failed ? (
          <AlertTriangle className="h-5 w-5 text-negative" aria-hidden />
        ) : (
          <Loader2 className="h-5 w-5 animate-spin text-accent" aria-hidden />
        )}
        <div className="min-w-0">
          <p className="text-body font-medium text-text-primary">
            {STAGE_LABELS[progress.stage] ?? progress.stage}
          </p>
          {progress.message ? (
            <p className="text-caption text-text-muted">{progress.message}</p>
          ) : null}
        </div>
        <span className="ml-auto shrink-0 text-right">
          <span className="block text-meta font-semibold text-text-secondary num">{percent}%</span>
          {elapsed ? (
            <span className="block text-caption text-text-muted num">{elapsed}</span>
          ) : null}
        </span>
      </div>

      {waiting ? (
        <div
          className="flex items-start gap-2 rounded-card border border-border bg-surface-muted px-3 py-2"
          role="status"
        >
          <Clock className="mt-px h-3.5 w-3.5 shrink-0 text-text-muted" aria-hidden />
          <p className="text-caption text-text-secondary">
            <span className="font-medium text-text-primary">
              {progress.queueAhead === 0
                ? "Next in line for a model worker."
                : `${progress.queueAhead} ahead in the queue.`}
            </span>{" "}
            Fitting models is the one part of a run that needs a whole core, so only a few happen
            at once. This one has not started yet — it is not stuck, and you can close this and be
            told when it lands.
          </p>
        </div>
      ) : null}

      {progress.isReconnecting ? (
        <p className="flex items-center gap-1.5 text-caption text-text-muted" role="status">
          <Loader2 className="h-3 w-3 animate-spin" aria-hidden />
          Live updates interrupted; reconnecting. The forecast is still running on the server.
        </p>
      ) : null}

      {progress.isPolling ? (
        <p className="flex items-center gap-1.5 text-caption text-text-muted" role="status">
          <Loader2 className="h-3 w-3 animate-spin" aria-hidden />
          Live updates unavailable; checking for progress every 2 seconds instead.
        </p>
      ) : null}

      <div
        className="h-1.5 w-full overflow-hidden rounded-full bg-surface-muted"
        role="progressbar"
        aria-valuenow={percent}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <div
          className={cn(
            "h-full rounded-full transition-[width] duration-300",
            failed ? "bg-negative" : done ? "bg-positive" : "bg-accent",
            waiting && "animate-queue-stripe bg-queue-stripe bg-stripe",
          )}
          style={{ width: `${Math.max(percent, 3)}%` }}
        />
      </div>

      <ol className="space-y-1.5">
        {stages.map((stage, index) => {
          const isDone = done || (currentIndex >= 0 && index < currentIndex);
          const isCurrent = !done && index === currentIndex;
          return (
            <li key={stage} className="flex items-center gap-2">
              <span
                className={cn(
                  "h-1.5 w-1.5 rounded-full",
                  isDone ? "bg-positive" : isCurrent ? "bg-accent" : "bg-border-strong",
                )}
                aria-hidden
              />
              <span
                className={cn(
                  "text-caption",
                  isDone || isCurrent ? "text-text-primary" : "text-text-muted",
                )}
              >
                {STAGE_LABELS[stage]}
              </span>
            </li>
          );
        })}
      </ol>

      {progress.error ? (
        <div className="flex items-start gap-2 rounded-card border border-negative-border bg-negative-soft px-3 py-2">
          <AlertTriangle className="mt-px h-3.5 w-3.5 shrink-0 text-negative" aria-hidden />
          <p className="text-caption text-negative">{progress.error}</p>
        </div>
      ) : null}

      {done ? (
        <p className="rounded-card border border-positive-border bg-positive-soft px-3 py-2 text-caption text-positive">
          Forecast complete. The dashboard now reflects this run.
        </p>
      ) : null}
    </div>
  );
}
