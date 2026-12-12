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
import { useEffect, useMemo, useReducer, useRef, useState, type ReactNode } from "react";

import { BatchProgress } from "@/components/dashboard/batch-progress";
import { DataQualityPanel } from "@/components/dashboard/data-quality-panel";
import {
  LOST_BATCH_COPY,
  LOST_RUN_COPY,
  STALLED_COPY,
  runClock,
  useRetryTrackedRun,
} from "@/components/dashboard/forecast-activity";
import { useWatchedBatch, useWatchedRun } from "@/components/dashboard/forecast-run-watcher";
import {
  INITIAL_RUN_DRAFT,
  NONE,
  NO_REPEAT,
  PLAIN,
  RUN_MODE_COPY,
  isEdited,
  runDraftReducer,
  runSettings,
  toggled,
  type MetricFocus,
  type RunForm,
  type RunFormAction,
  type RunPreset,
} from "@/components/dashboard/run-form";
import { Modal, confirmDiscard } from "@/components/ui/modal";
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
  useRetryForecastBatch,
  useStartForecast,
  useStartForecastBatch,
} from "@/hooks/use-dashboard";
import {
  STAGE_LABELS,
  runPhase,
  stagesFor,
  useElapsed,
  useStalled,
  type ForecastProgress,
} from "@/hooks/use-forecast-progress";
import { MAX_GROUPING_DEPTH } from "@/lib/api";
import { errorMessage } from "@/lib/errors";
import { humanizeModel } from "@/lib/format";
import { PROVIDERS, llmRunFields, loadLlmConfig } from "@/lib/llm-config";
import { cn } from "@/lib/utils";
import { useUiStore } from "@/stores/ui-store";
import type {
  ForecastFrequency,
  GapFill,
  MeasureAggregation,
  ModelCapability,
  ModelKind,
  OutlierTreatment,
} from "@/types/api";

const MAX_PLANS = 4;
export const REPEAT_OPTIONS = [
  { value: NO_REPEAT, label: "Not on a schedule" },
  { value: "60", label: "Hourly" },
  { value: "360", label: "Every 6 hours" },
  { value: "1440", label: "Daily" },
  { value: "10080", label: "Weekly" },
  { value: "43200", label: "Every 30 days" },
];

const FREQUENCIES: SelectOption<ForecastFrequency>[] = [
  { value: "hourly", label: "Hourly", hint: "One point per hour" },
  { value: "daily", label: "Daily", hint: "One point per day" },
  { value: "weekly", label: "Weekly", hint: "One point per week" },
  { value: "monthly", label: "Monthly", hint: "One point per month" },
  { value: "quarterly", label: "Quarterly", hint: "One point per quarter" },
  { value: "yearly", label: "Yearly", hint: "One point per year" },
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

const METRIC_FOCUS: SelectOption<MetricFocus>[] = [
  { value: "balanced", label: "Balanced", hint: "wMAPE 50 · MASE 30 · RMSE 20" },
  { value: "wmape", label: "Weighted MAPE", hint: "Favours accuracy on high-volume periods" },
  { value: "mase", label: "Scaled error (MASE)", hint: "Favours beating the naive forecast" },
  { value: "rmse", label: "RMSE", hint: "Punishes large misses hardest" },
];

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

const FOOTER_NOTE = "mr-auto min-w-0 flex-1 basis-56 text-caption text-negative";

type RunField = "dataset" | "levels" | "models" | "grouping" | "quality";

interface RunProblem {
  message: string;
  field?: RunField;
}

function reveal(form: HTMLElement | null, field: RunField): void {
  const region = form?.querySelector<HTMLElement>(`[data-run-field="${field}"]`);
  if (!region) return;
  region.scrollIntoView?.({ block: "center" });
  const control =
    region.querySelector<HTMLElement>(
      "input:not([disabled]), select:not([disabled]), button:not([disabled])",
    ) ?? region;
  control.focus({ preventScroll: true });
}

export function ForecastModal() {
  const modal = useUiStore((state) => state.modal);
  const closeModal = useUiStore((state) => state.closeModal);
  const detail = useUiStore(
    (state) =>
      state.tracked.find(
        (item) =>
          item.kind === state.trackedDetail?.kind && item.id === state.trackedDetail.id,
      ) ?? null,
  );
  const track = useUiStore((state) => state.track);
  const openTracked = useUiStore((state) => state.openTracked);
  const stopTracking = useUiStore((state) => state.stopTracking);
  const showRunForm = useUiStore((state) => state.showRunForm);
  const setRunId = useUiStore((state) => state.setRunId);
  const targetDatasetId = useUiStore((state) => state.modalTargetId);
  const open = modal === "configure-forecast";
  const router = useRouter();
  const pathname = usePathname();

  const runDetailId = detail?.kind === "run" ? detail.id : null;
  const batchDetailId = detail?.kind === "batch" ? detail.id : null;
  const { progress, run: watchedRun } = useWatchedRun(runDetailId);
  const { batch, lost: batchLost } = useWatchedBatch(batchDetailId);
  const phase = runPhase(progress);
  const stalled = useStalled(progress.heardAt, runDetailId !== null && phase === "running");

  const { data: datasets } = useDatasets({ limit: PICKER_LIMIT });
  const startMutation = useStartForecast();
  const batchMutation = useStartForecastBatch();
  const planMutation = useCreateForecastPlan();
  const retryBatchMutation = useRetryForecastBatch();
  const retriedRun = useRetryTrackedRun();
  const cancelMutation = useCancelForecastRun();

  const [draft, step] = useReducer(runDraftReducer, INITIAL_RUN_DRAFT);
  const { form } = draft;
  const edited = useMemo(() => isEdited(draft), [draft]);
  const dispatch = (action: RunFormAction) => step({ type: "edit", action });
  const {
    datasetId,
    name,
    frequency,
    horizon,
    confidence,
    targetColumn,
    extraMeasures,
    measureAggregations,
    units,
    levels,
    forecastEach,
    weightColumn,
    aggregation,
    gapFill,
    outlierTreatment,
    repeatEvery,
    repeatOnNewData,
    llmProvider,
    maxFolds,
    seriesLimit,
    metricFocus,
    gbmDepth,
    autoTuneGbm,
    gbmLearningRate,
    runMode,
    selectedModels,
    selectedDrivers,
    plannedDrivers,
    availabilityDriver,
    prophetCps,
    outlierMad,
    penaltyScale,
  } = form;
  const patch = (changes: Partial<RunForm>) => dispatch({ type: "patch", changes });

  const [showAdvanced, setShowAdvanced] = useState(false);
  const [hasKey, setHasKey] = useState(false);

  useEffect(() => {
    const config = loadLlmConfig();
    const configured = Boolean(config.apiKey.trim());
    setHasKey(configured);
    step({
      type: "seed",
      action: { type: "patch", changes: { llmProvider: configured ? config.provider : PLAIN } },
    });
  }, []);

  const providerLabel =
    PROVIDERS.find((provider) => provider.value === llmProvider)?.label ?? llmProvider;
  const { data: capabilities } = useCapabilities();
  const maxDepth = capabilities?.max_grouping_depth ?? MAX_GROUPING_DEPTH;

  const models = useMemo<ModelCapability[]>(
    () => capabilities?.models ?? FALLBACK_MODELS,
    [capabilities],
  );
  const availableModels = useMemo(() => models.filter((m) => m.available), [models]);
  const blockedModels = useMemo(() => models.filter((m) => !m.available), [models]);

  const runnableSelection = useMemo(
    () => selectedModels.filter((m) => availableModels.some((a) => a.model === m)),
    [selectedModels, availableModels],
  );
  const prophetSelected =
    runnableSelection.includes("prophet") &&
    availableModels.some((m) => m.model === "prophet");
  const [problem, setProblem] = useState<RunProblem | null>(null);
  const [confirmingCancel, setConfirmingCancel] = useState(false);
  const formBody = useRef<HTMLDivElement>(null);

  const fieldError = (field: RunField) =>
    problem?.field === field ? problem.message : undefined;

  useEffect(() => {
    setProblem(null);
  }, [form]);

  useEffect(() => {
    if (problem?.field) reveal(formBody.current, problem.field);
  }, [problem]);

  const { data: dataset } = useDataset(datasetId || null);
  const { data: profile } = useDatasetProfile(datasetId || null);
  const { data: published } = useDatasetDrivers(datasetId || null);

  const maxSeries = profile?.max_series;
  const effectiveSeriesLimit = Math.min(seriesLimit, maxSeries ?? seriesLimit);

  const tooDeep = levels.length > maxDepth;
  const quality = useDatasetQuality(datasetId || null, {
    time_column: dataset?.time_column ?? null,
    target_column: targetColumn || null,
    frequency,
    aggregation,
    gap_fill: gapFill,
    group_by: tooDeep ? [] : levels,
    max_series: effectiveSeriesLimit,
  });

  const seeded = useRef(false);

  useEffect(() => {
    if (!open) {
      seeded.current = false;
      return;
    }
    if (seeded.current) return;

    if (targetDatasetId) {
      step({ type: "seed", action: { type: "patch", changes: { datasetId: targetDatasetId } } });
      seeded.current = true;
      return;
    }
    if (datasetId) {
      seeded.current = true;
      return;
    }
    const first = datasets?.rows[0];
    if (first) {
      step({ type: "seed", action: { type: "patch", changes: { datasetId: first.id } } });
      seeded.current = true;
    }
  }, [open, targetDatasetId, datasets, datasetId]);

  useEffect(() => {
    if (dataset) step({ type: "seed", action: { type: "dataset", dataset } });
  }, [dataset]);

  useEffect(() => {
    if (profile?.max_series) {
      step({
        type: "seed",
        action: { type: "patch", changes: { seriesLimit: profile.max_series } },
      });
    }
  }, [profile?.dataset_id, profile?.max_series]);

  useEffect(() => {
    if (!open) {
      setProblem(null);
      startMutation.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  useEffect(() => {
    setConfirmingCancel(false);
  }, [runDetailId, open]);

  const failedToStart = (mutationError: unknown) =>
    setProblem({ message: errorMessage(mutationError) });

  function handleRun() {
    if (!datasetId) {
      setProblem({ message: "Choose a dataset to forecast.", field: "dataset" });
      return;
    }
    if (forecastEach && tooDeep) {
      setProblem({
        message: `A run can split by at most ${maxDepth} columns. Remove ${
          levels.length - maxDepth
        } of the levels.`,
        field: "levels",
      });
      return;
    }
    if (runnableSelection.length === 0) {
      setProblem({
        message:
          selectedModels.length === 0
            ? "Tick at least one candidate model — there is nothing to backtest."
            : `${selectedModels.map(humanizeModel).join(", ")} ${
                selectedModels.length === 1 ? "is" : "are"
              } not available on this server. Tick one of the others to run a backtest.`,
        field: "models",
      });
      return;
    }
    if (refused) {
      setProblem({ message: refusedReason, field: "grouping" });
      return;
    }
    if (quality.data?.blocked) {
      setProblem({
        message:
          quality.data.issues.find((issue) => issue.severity === "severe")?.remedy ??
          "Fix the problems in the data check before running a forecast.",
        field: "quality",
      });
      return;
    }
    setProblem(null);

    const settings = runSettings(
      form,
      grain,
      runnableSelection,
      availableModels.length,
      llmProvider === PLAIN
        ? llmRunFields({ ...loadLlmConfig(), apiKey: "" })
        : llmRunFields({ ...loadLlmConfig(), provider: llmProvider }),
    );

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
          onSuccess: (started) => {
            step({ type: "submitted" });
            track({ kind: "batch", id: started.id, name: started.name });
            openTracked("batch", started.id);
          },
          onError: failedToStart,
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
          onSuccess: (plan) => watchStarted(plan.runs[0]),
          onError: failedToStart,
        },
      );
      return;
    }

    startMutation.mutate(run, {
      onSuccess: watchStarted,
      onError: failedToStart,
    });
  }

  function watchStarted(started: { id: string; name: string } | undefined) {
    step({ type: "submitted" });
    if (!started) return;
    track({ kind: "run", id: started.id, name: started.name });
    openTracked("run", started.id);
  }

  async function leave(then: () => void) {
    if (edited && !(await confirmDiscard())) return;
    then();
  }

  function handleRetryBatch() {
    if (batchDetailId) retryBatchMutation.mutate(batchDetailId);
  }

  function handleNewForecast() {
    showRunForm();
    setProblem(null);
  }

  function handleClose() {
    if (detail?.outcome === "completed") stopTracking(detail.kind, detail.id);
    closeModal();
  }

  function handleStopWatching() {
    if (detail) stopTracking(detail.kind, detail.id);
    closeModal();
  }

  function handleOpenReports() {
    closeModal();
    router.push("/reports");
  }

  function handleViewForecast() {
    if (runDetailId) {
      setRunId(runDetailId);
      stopTracking("run", runDetailId);
    }
    closeModal();
    if (pathname !== "/dashboard") router.push("/dashboard");
  }

  function handleCancelRun() {
    if (!runDetailId) return;
    cancelMutation.mutate(runDetailId);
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
  const refusedReason =
    grouping?.message ?? "This grouping makes more series than a run can forecast.";
  const blockedReason =
    quality.data?.issues.find((issue) => issue.severity === "severe")?.message ??
    "The data check found a problem to fix before this can run.";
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
      title={
        detail
          ? (watchedRun?.name ?? batch?.name ?? detail.name ?? "Forecast progress")
          : "Run forecast"
      }
      description={
        batchDetailId
          ? "One run for each measure, under one batch."
          : "Fits every eligible candidate model, backtests them, and selects a winner."
      }
      size="md"
      busy={startMutation.isPending || batchMutation.isPending || planMutation.isPending}
      busyHint="The run is being started. This closes as soon as it has an id."
      dirty={edited}
      footer={
        batchDetailId ? (
          <>
            <Button variant="ghost" onClick={handleNewForecast}>
              New forecast
            </Button>
            {batchLost ? (
              <>
                <Button variant="ghost" onClick={() => void leave(handleStopWatching)}>
                  Stop watching
                </Button>
                <Button variant="secondary" onClick={() => void leave(handleOpenReports)}>
                  Open in Reports
                </Button>
              </>
            ) : null}
            {batch && batch.counts.failed > 0 && batch.counts.active === 0 ? (
              <Button
                variant="secondary"
                onClick={handleRetryBatch}
                loading={retryBatchMutation.isPending}
              >
                Retry failed
              </Button>
            ) : null}
            <Button variant="primary" onClick={() => void leave(handleClose)}>
              {batch?.state === "running" ? "Run in background" : "Close"}
            </Button>
          </>
        ) : runDetailId && phase === "completed" ? (
          <>
            <Button variant="ghost" onClick={handleNewForecast}>
              New forecast
            </Button>
            <Button variant="primary" onClick={() => void leave(handleViewForecast)}>
              View forecast
            </Button>
          </>
        ) : runDetailId && phase === "lost" ? (
          <>
            <Button variant="ghost" onClick={() => void leave(handleStopWatching)}>
              Stop watching
            </Button>
            <Button variant="primary" onClick={() => void leave(handleOpenReports)}>
              Open in Reports
            </Button>
          </>
        ) : runDetailId && (phase === "failed" || phase === "cancelled") ? (
          <>
            <Button variant="ghost" onClick={() => void leave(handleClose)}>
              Close
            </Button>
            <Button variant="secondary" onClick={handleNewForecast}>
              New forecast
            </Button>
            <Button
              variant="primary"
              onClick={() => retriedRun.retry(runDetailId)}
              loading={retriedRun.isPending}
            >
              Retry
            </Button>
          </>
        ) : runDetailId ? (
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
              <Button variant="ghost" onClick={handleNewForecast}>
                New forecast
              </Button>
              <Button variant="danger" onClick={() => setConfirmingCancel(true)}>
                Cancel forecast
              </Button>
              <Button variant="secondary" onClick={() => void leave(handleClose)}>
                Run in background
              </Button>
            </>
          )
        ) : (
          <>
            {problem ? (
              <p role="alert" className={FOOTER_NOTE}>
                {problem.message}
              </p>
            ) : blocked || refused ? (
              <p role="status" className={FOOTER_NOTE}>
                {blocked ? blockedReason : refusedReason}{" "}
                <button
                  type="button"
                  onClick={() => reveal(formBody.current, blocked ? "quality" : "grouping")}
                  className="font-medium underline underline-offset-2"
                >
                  {blocked ? "Show the data check" : "Show the grouping"}
                </button>
              </p>
            ) : null}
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
            >
              {batchMeasures.length > 1
                ? `Run ${batchMeasures.length} forecasts`
                : repeating
                  ? "Run and repeat"
                  : "Run forecast"}
            </Button>
          </>
        )
      }
    >
      {batchDetailId ? (
        batchLost ? (
          <InlineError tone="warning" message={`${LOST_BATCH_COPY}. Its runs are listed under Reports.`} />
        ) : (
          <BatchProgress batch={batch} />
        )
      ) : runDetailId ? (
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
            grouped={watchedRun ? watchedRun.group_by.length > 0 : grain.length > 0}
            clock={runClock(watchedRun)}
            stalled={stalled}
          />
        </div>
      ) : (
        <div ref={formBody} className="space-y-4">
          <div data-run-field="dataset">
            <Field label="Dataset" required error={fieldError("dataset")}>
              <Select
                value={datasetId}
                onChange={(next) => patch({ datasetId: next })}
                placeholder="Select a dataset…"
                options={(datasets?.rows ?? []).map((item) => ({
                  value: item.id,
                  label: item.name,
                  hint: `${item.row_count.toLocaleString()} rows · ${item.column_count} columns`,
                }))}
              />
            </Field>
          </div>

          <Field label="Run name">
            <Input value={name} onChange={(event) => patch({ name: event.target.value })} />
          </Field>

          <Section title="What to forecast">
            <div className="mb-3">
              <Field label="Measure" hint="Any numeric column in this dataset" required>
                <Select
                  value={targetColumn}
                  onChange={(next) => dispatch({ type: "target", name: next, dataset })}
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
                            onClick={() => dispatch({ type: "measure", name: column.name, dataset })}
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
                                ? patch({ aggregation: next })
                                : patch({
                                    measureAggregations: { ...measureAggregations, [measure]: next },
                                  })
                            }
                            options={AGGREGATIONS}
                          />
                        </td>
                        <td className="py-1.5">
                          <Input
                            value={units[measure] ?? ""}
                            onChange={(event) =>
                              patch({ units: { ...units, [measure]: event.target.value } })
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
                <Select value={frequency} onChange={(next) => patch({ frequency: next })} options={FREQUENCIES} />
              </Field>

              <Field label="How far ahead" hint="How many periods to forecast" required>
                <Input
                  type="number"
                  min={1}
                  max={365}
                  value={horizon}
                  onChange={(event) => patch({ horizon: Number(event.target.value) || 1 })}
                />
              </Field>

              <Field label="Confidence" hint="How often the real number should land inside the range">
                <Input
                  type="number"
                  min={51}
                  max={99}
                  value={confidence}
                  onChange={(event) => patch({ confidence: Number(event.target.value) || 80 })}
                />
              </Field>
            </div>
          </Section>

          <Section
            title="Break it down"
            note={splits.length === 0 ? "Optional" : splits.join(" · ")}
          >
            <p className="mb-1.5 text-caption text-text-muted">
              Region, store, channel — one series per value, each level within the one above.
            </p>
            <ol className="space-y-2" aria-label="Grouping levels, outermost first">
              {levels.map((level, index) => (
                <li
                  key={`${index}-${level}`}
                  data-run-field={index === levels.length - 1 ? "levels" : undefined}
                  className="flex items-end gap-2"
                >
                  <div className="min-w-0 flex-1">
                    <Field
                      label={index === 0 ? "Split by" : `Level ${index + 1}, within the one above`}
                      error={index === levels.length - 1 ? fieldError("levels") : undefined}
                    >
                      <DimensionSelect
                        value={level}
                        onChange={(next) => dispatch({ type: "level", index, name: next })}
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
                      onClick={() => dispatch({ type: "raise", index })}
                      aria-label={`Move ${level} up a level`}
                    >
                      <ArrowUp className="h-3.5 w-3.5" aria-hidden />
                    </Button>
                  ) : null}
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => dispatch({ type: "level", index, name: NONE })}
                    aria-label={`Remove ${level}`}
                  >
                    <X className="h-3.5 w-3.5" aria-hidden />
                  </Button>
                </li>
              ))}
            </ol>
            {tooDeep ? (
              <p className="mt-2 text-caption text-warning">
                The saved mapping splits by {levels.length} columns, and a run can split by at
                most {maxDepth}. Remove {levels.length - maxDepth} so no
                series are merged without you choosing which.
              </p>
            ) : null}
            {levels.length < maxDepth && nextLevel ? (
              <Button
                size="sm"
                variant="ghost"
                className="mt-2"
                onClick={() => patch({ levels: [...levels, nextLevel.name] })}
              >
                <Plus className="h-3.5 w-3.5" aria-hidden />
                {levels.length === 0 ? "Split by a column" : "Add a level"}
              </Button>
            ) : null}
            <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-3">
              <Field label="Weight by" hint="Make bigger periods count for more">
                <DimensionSelect
                  value={weightColumn}
                  onChange={(next) => patch({ weightColumn: next })}
                  options={numerics
                    .map((column) => column.name)
                    .filter((name) => !batchMeasures.includes(name))}
                />
              </Field>
            </div>

            {splits.length > 0 ? (
              <label
                data-run-field="grouping"
                className="mt-3 flex cursor-pointer items-start gap-2.5 rounded-button border border-border bg-surface-muted p-3"
              >
                <input
                  type="checkbox"
                  checked={forecastEach}
                  onChange={(event) => patch({ forecastEach: event.target.checked })}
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
                          {grainSize.toLocaleString()} series by {splits.join(", then ")},
                          limited to {effectiveSeriesLimit.toLocaleString()}. The largest{" "}
                          {ownModels.toLocaleString()} each get their own model; the other{" "}
                          {pooledSeries.toLocaleString()} are pooled into “Others”, so the total
                          stays whole.
                        </>
                      ) : (
                        <>
                          {grouping ? "" : "About "}
                          {grainSize.toLocaleString()} series by {splits.join(", then ")},
                          each with its own model, reconciled so the levels still add up. They
                          appear under Series.
                        </>
                      )
                    ) : (
                      <>
                        Off, {splits.length > 2 ? "only the first two splits are" : "the splits are"}{" "}
                        charts and one model covers the total. On, every series is forecast in
                        its own right and listed under Series.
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
                <Select
                  value={aggregation}
                  onChange={(next) => patch({ aggregation: next })}
                  options={AGGREGATIONS}
                />
              </Field>

              <Field label="Missing periods" hint="Keeps the calendar regular">
                <Select value={gapFill} onChange={(next) => patch({ gapFill: next })} options={GAP_FILLS} />
              </Field>

              <Field label="Outliers" hint="Handles one-off spikes">
                <Select
                  value={outlierTreatment}
                  onChange={(next) => patch({ outlierTreatment: next })}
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
                <div className="mt-3" data-run-field="quality" tabIndex={-1}>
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
            title="Candidate models"
            note={runMode === "custom" ? `${runnableSelection.length} of ${availableModels.length} selected` : `${RUN_MODE_COPY[runMode].label} mode`}
          >
            <div className="mb-3 grid grid-cols-1 gap-2 sm:grid-cols-3">
              {(Object.keys(RUN_MODE_COPY) as RunPreset[]).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  onClick={() => dispatch({ type: "preset", mode })}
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
              The engine still removes models that do not fit the series shape. Change any tick to create a custom run.
            </p>
            {fieldError("models") ? (
              <p id="run-models-error" className="mb-1.5 text-caption text-negative">
                {fieldError("models")}
              </p>
            ) : null}
            <div
              role="group"
              aria-label="Candidate models"
              aria-describedby={fieldError("models") ? "run-models-error" : undefined}
              data-run-field="models"
              className="grid grid-cols-2 gap-x-4 sm:grid-cols-3"
            >
              {models.map((m) => (
                <CheckRow
                  key={m.model}
                  label={m.label}
                  checked={m.available && selectedModels.includes(m.model)}
                  disabled={!m.available}
                  hint={m.reason ?? undefined}
                  note={m.available ? MODEL_NOTES[m.model] : undefined}
                  onChange={(next) => dispatch({ type: "model", model: m.model, on: next })}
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
                        patch({ selectedDrivers: toggled(selectedDrivers, col.name, next) })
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
                          patch({ plannedDrivers: toggled(plannedDrivers, plan.name, next) })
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
                      onChange={(next) => patch({ availabilityDriver: next })}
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
                    <Select
                      value={repeatEvery}
                      onChange={(next) => patch({ repeatEvery: next })}
                      options={REPEAT_OPTIONS}
                    />
                  </Field>
                  <label className="flex min-h-9 cursor-pointer items-center gap-2.5 text-meta text-text-primary">
                    <input
                      type="checkbox"
                      checked={repeatOnNewData}
                      onChange={(event) => patch({ repeatOnNewData: event.target.checked })}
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
                    max={12}
                    value={maxFolds}
                    onChange={(e) => dispatch({ type: "folds", folds: Number(e.target.value) || 5 })}
                  />
                </Field>

                <Field label="What matters most" hint="Which kind of mistake to avoid">
                  <Select
                    value={metricFocus}
                    onChange={(next) => patch({ metricFocus: next })}
                    options={METRIC_FOCUS}
                  />
                </Field>

                <div className="sm:col-span-2">
                  <CheckRow
                    label="Automatically tune gradient boosting"
                    checked={autoTuneGbm}
                    onChange={(next) => patch({ autoTuneGbm: next })}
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
                    onChange={(e) => patch({ gbmDepth: Number(e.target.value) || 3 })}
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
                    onChange={(e) => patch({ gbmLearningRate: Number(e.target.value) || 0.06 })}
                  />
                </Field>

                {prophetSelected ? (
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
                      onChange={(e) => patch({ prophetCps: Number(e.target.value) || 0.05 })}
                    />
                  </Field>
                ) : null}

                <Field label="Outlier MAD threshold" hint="Multiples of median absolute deviation (1 - 20)">
                  <Input
                    type="number"
                    step="0.5"
                    min={1}
                    max={20}
                    value={outlierMad}
                    onChange={(e) => patch({ outlierMad: Number(e.target.value) || 6.0 })}
                  />
                </Field>

                <Field label="Complexity penalty multiplier" hint="Scale algorithm complexity penalties (0 - 5)">
                  <Input
                    type="number"
                    step="0.1"
                    min={0}
                    max={5}
                    value={penaltyScale}
                    onChange={(e) => patch({ penaltyScale: Number(e.target.value) || 1.0 })}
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
                        patch({ seriesLimit: Math.max(1, Math.min(maxSeries ?? 500, next)) });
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
                  onChange={(next) => patch({ llmProvider: next })}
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
  clock,
  stalled,
}: {
  progress: ForecastProgress;
  grouped: boolean;
  clock: { startedAt: number | null; endedAt: number | null };
  stalled: boolean;
}) {
  const percent = Math.round(progress.progress * 100);
  const phase = runPhase(progress);
  const failed = progress.status === "failed";
  const cancelled = phase === "cancelled";
  const done = progress.status === "completed";
  const lost = phase === "lost";

  const stages = stagesFor(grouped, progress.hasQueued);
  const currentIndex = stages.indexOf(progress.stage);
  const elapsed = useElapsed(clock.startedAt, !done && !failed && !lost, clock.endedAt);
  const waiting = progress.queueAhead !== null;

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2.5">
        {done ? (
          <CheckCircle2 className="h-5 w-5 text-positive" aria-hidden />
        ) : cancelled ? (
          <X className="h-5 w-5 text-text-muted" aria-hidden />
        ) : failed ? (
          <AlertTriangle className="h-5 w-5 text-negative" aria-hidden />
        ) : lost ? (
          <AlertTriangle className="h-5 w-5 text-warning" aria-hidden />
        ) : (
          <Loader2 className="h-5 w-5 animate-spin text-accent" aria-hidden />
        )}
        <div className="min-w-0">
          <p className="text-body font-medium text-text-primary">
            {lost ? LOST_RUN_COPY : (STAGE_LABELS[progress.stage] ?? progress.stage)}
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

      {lost ? (
        <InlineError
          tone="warning"
          message="Its progress can no longer be read. It may have been cleared, or the server is not answering. Look for it under Reports."
        />
      ) : null}

      {stalled && !lost ? (
        <p className="flex items-center gap-1.5 text-caption text-warning" role="status">
          <Clock className="h-3 w-3 shrink-0" aria-hidden />
          {STALLED_COPY}.
        </p>
      ) : null}

      {progress.isReconnecting && !lost ? (
        <p className="flex items-center gap-1.5 text-caption text-text-muted" role="status">
          <Loader2 className="h-3 w-3 animate-spin" aria-hidden />
          Live updates interrupted; reconnecting. The forecast is still running on the server.
        </p>
      ) : null}

      {progress.isPolling && !lost ? (
        <p className="flex items-center gap-1.5 text-caption text-text-muted" role="status">
          <Loader2 className="h-3 w-3 animate-spin" aria-hidden />
          Live updates unavailable; checking for progress every 2 seconds instead.
        </p>
      ) : null}

      <div
        className="h-1.5 w-full overflow-hidden rounded-none bg-surface-muted"
        role="progressbar"
        aria-valuenow={percent}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <div
          className={cn(
            "h-full rounded-none transition-[width] duration-300",
            cancelled || lost
              ? "bg-border-strong"
              : failed
                ? "bg-negative"
                : done
                  ? "bg-positive"
                  : "bg-accent",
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

      {progress.error && cancelled ? (
        <p className="rounded-card border border-border bg-surface-muted px-3 py-2 text-caption text-text-secondary">
          {progress.error}
        </p>
      ) : progress.error ? (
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
