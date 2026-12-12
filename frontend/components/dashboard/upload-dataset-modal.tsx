"use client";


import { FileSpreadsheet, UploadCloud } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { AGGREGATIONS } from "@/components/dashboard/forecast-modal";
import { Modal } from "@/components/ui/modal";
import { Button, Field, InlineError, Input } from "@/components/ui/primitives";
import { Select } from "@/components/ui/select";
import {
  useAcceptMapping,
  useCapabilities,
  useConfigureDataset,
  useDatasetMapping,
  useUploadDataset,
} from "@/hooks/use-dashboard";
import { MAX_COVARIATES, MAX_GROUPING_DEPTH, type DateOrder } from "@/lib/api";
import { errorMessage } from "@/lib/errors";
import { formatBytes, formatInteger } from "@/lib/format";
import { cn } from "@/lib/utils";
import { toast } from "@/stores/toast-store";
import { useUiStore } from "@/stores/ui-store";
import type {
  DatasetUploadResponse,
  ForecastFrequency,
  MappingProposal,
  MeasureAggregation,
} from "@/types/api";

const DATE_ORDERS = [
  { value: "auto", label: "Detect from the data" },
  { value: "day_first", label: "Day first — 15/01/2024" },
  { value: "month_first", label: "Month first — 01/15/2024" },
];

const FREQUENCIES: { value: ForecastFrequency; label: string }[] = [
  { value: "hourly", label: "Hourly" },
  { value: "daily", label: "Daily" },
  { value: "weekly", label: "Weekly" },
  { value: "monthly", label: "Monthly" },
  { value: "quarterly", label: "Quarterly" },
  { value: "yearly", label: "Yearly" },
];

const MAX_MB = 20;

export function UploadDatasetModal() {
  const modal = useUiStore((state) => state.modal);
  const closeModal = useUiStore((state) => state.closeModal);
  const openModal = useUiStore((state) => state.openModal);
  const open = modal === "upload-dataset";

  const uploadMutation = useUploadDataset();
  const configureMutation = useConfigureDataset();
  const acceptMutation = useAcceptMapping();
  const fileInput = useRef<HTMLInputElement>(null);

  const [result, setResult] = useState<DatasetUploadResponse | null>(null);
  const [timeColumn, setTimeColumn] = useState("");
  const [targetColumn, setTargetColumn] = useState("");
  const [frequency, setFrequency] = useState<ForecastFrequency>("monthly");
  const [horizon, setHorizon] = useState(6);
  const [localError, setLocalError] = useState<string | null>(null);
  const [pendingFile, setPendingFile] = useState<File | null>(null);
  const [dateOrder, setDateOrder] = useState<DateOrder>("auto");
  const [activeTab, setActiveTab] = useState<"mapping" | "profiling" | "preview">("mapping");
  const [seriesKeys, setSeriesKeys] = useState<string[]>([]);
  const [drivers, setDrivers] = useState<string[]>([]);
  const [aggregation, setAggregation] = useState<MeasureAggregation | null>(null);

  const { data: capabilities } = useCapabilities();
  const maxDepth = capabilities?.max_grouping_depth ?? MAX_GROUPING_DEPTH;
  const maxDrivers = capabilities?.max_covariates ?? MAX_COVARIATES;
  const mapping = useDatasetMapping(result?.dataset.id);
  const proposal = mapping.data;

  useEffect(() => {
    if (!proposal || !result) return;
    const names = new Set(result.profile.columns.map((column) => column.name));
    if (proposal.date_col && names.has(proposal.date_col)) setTimeColumn(proposal.date_col);
    if (proposal.target_col && names.has(proposal.target_col)) setTargetColumn(proposal.target_col);
    if (proposal.frequency) setFrequency(proposal.frequency);
    setSeriesKeys(proposal.series_keys.filter((name) => names.has(name)));
    setDrivers(proposal.covariates.filter((name) => names.has(name)));
    setAggregation(proposal.aggregation);
  }, [proposal, result]);

  useEffect(() => {
    if (!open) {
      setResult(null);
      setLocalError(null);
      uploadMutation.reset();
      configureMutation.reset();
      acceptMutation.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  function handleFile(file: File | undefined) {
    if (!file) return;


    if (file.size > MAX_MB * 1024 * 1024) {
      setLocalError(
        `${file.name} is ${formatBytes(file.size)}, over the ${MAX_MB} MB limit. Filter or aggregate the data first.`,
      );
      return;
    }

    setLocalError(null);
    setPendingFile(file);
    uploadMutation.mutate(
      { file, dateOrder },
      {
        onSuccess: (response) => {
          setResult(response);
          const profile = response.profile;
          setTimeColumn(
            response.dataset.time_column ?? profile.time_column_suggestions[0]?.name ?? "",
          );
          setTargetColumn(
            response.dataset.target_column ?? profile.target_column_suggestions[0]?.name ?? "",
          );
          setFrequency(profile.detected_frequency ?? "monthly");
          setHorizon(response.dataset.horizon ?? 6);
        },
      },
    );
  }

  function handleConfirm() {
    if (!result) return;
    if (!timeColumn || !targetColumn) {
      setLocalError("Select both a time column and a forecast target.");
      return;
    }
    if (timeColumn === targetColumn) {
      setLocalError("The time column and target column must be different.");
      return;
    }
    if (seriesKeys.length > maxDepth) {
      setLocalError(
        `Choose at most ${maxDepth} columns to make one series per row. Remove ${
          seriesKeys.length - maxDepth
        }.`,
      );
      return;
    }

    if (proposal) {
      acceptMutation.mutate(
        {
          id: result.dataset.id,
          date_col: timeColumn,
          target_col: targetColumn,
          series_keys: seriesKeys.filter((name) => keyChoices.includes(name)),
          covariates: drivers.filter((name) => driverChoices.includes(name)),
          frequency,
          aggregation: aggregation ?? undefined,
        },
        { onSuccess: configure, onError: (error) => setLocalError(errorMessage(error)) },
      );
      return;
    }
    configure();
  }

  function configure() {
    if (!result) return;
    configureMutation.mutate(
      {
        id: result.dataset.id,
        time_column: timeColumn,
        target_column: targetColumn,
        frequency,
        horizon,
      },
      {
        onSuccess: (dataset) => {
          toast.success(
            `${dataset.name} is ready`,
            `Forecasting ${dataset.target_column} by ${dataset.time_column}.`,
          );
          closeModal();
          openModal("configure-forecast");
        },
        onError: (error) => setLocalError(errorMessage(error)),
      },
    );
  }

  const profile = result?.profile;
  const keyChoices = (profile?.columns ?? [])
    .filter(
      (column) =>
        column.name !== timeColumn &&
        column.name !== targetColumn &&
        !drivers.includes(column.name) &&
        (column.role === "dimension" || column.kind === "categorical" || column.kind === "text"),
    )
    .map((column) => column.name);
  const driverChoices = (profile?.columns ?? [])
    .filter(
      (column) =>
        column.kind === "numeric" &&
        column.name !== targetColumn &&
        column.name !== timeColumn &&
        !seriesKeys.includes(column.name),
    )
    .map((column) => column.name);
  const ambiguousDates = Boolean(
    profile?.warnings.some((warning) => warning.includes("day/month")),
  );
  const failure = localError ?? (uploadMutation.error ? errorMessage(uploadMutation.error) : null);

  return (
    <Modal
      open={open}
      onClose={closeModal}
      title="Upload dataset"
      description={`CSV or XLSX, up to ${MAX_MB} MB.`}
      size="lg"
      busy={uploadMutation.isPending || configureMutation.isPending || acceptMutation.isPending}
      busyHint="The file is still uploading. Closing now would lose it."
      footer={
        result ? (
          <>
            <Button variant="ghost" onClick={closeModal}>
              Cancel
            </Button>
            <Button
              variant="primary"
              onClick={handleConfirm}
              loading={configureMutation.isPending || acceptMutation.isPending}
            >
              Continue
            </Button>
          </>
        ) : (
          <Button variant="ghost" onClick={closeModal}>
            Cancel
          </Button>
        )
      }
    >
      {!result ? (
        <div className="space-y-3">
          <FlowSteps current={1} />
          <button
            type="button"
            onClick={() => fileInput.current?.click()}
            disabled={uploadMutation.isPending}
            className={cn(
              "flex w-full flex-col items-center justify-center gap-2 rounded-button",
              "border border-dashed border-border-strong bg-surface-muted px-6 py-10",
              "transition-colors duration-fast hover:border-accent hover:bg-accent-soft",
              "disabled:cursor-wait disabled:opacity-70",
            )}
          >
            <UploadCloud className="h-6 w-6 text-text-muted" aria-hidden />
            <span className="text-body font-medium text-text-primary">
              {uploadMutation.isPending ? "Uploading and profiling…" : "Choose a file"}
            </span>
            <span className="text-caption text-text-muted">
              CSV, TSV or XLSX · maximum {MAX_MB} MB
            </span>
          </button>

          <input
            ref={fileInput}
            type="file"
            accept=".csv,.tsv,.txt,.xlsx,.xlsm"
            className="hidden"
            onChange={(event) => handleFile(event.target.files?.[0])}
          />

          <InlineError message={failure ?? undefined} className="px-3 py-2" />
        </div>
      ) : (
        <div className="space-y-4">
          <FlowSteps current={2} />

          <div className="flex items-center gap-2.5 rounded-card border border-border bg-surface-muted px-3 py-2.5">
            <FileSpreadsheet className="h-4 w-4 shrink-0 text-text-secondary" aria-hidden />
            <div className="min-w-0 flex-1">
              <p className="truncate text-meta font-medium text-text-primary">
                {result.dataset.original_filename ?? result.dataset.name}
              </p>
              <p className="text-caption text-text-muted">
                {formatInteger(profile?.row_count ?? 0)} rows ·{" "}
                {profile?.column_count ?? 0} columns ·{" "}
                {formatInteger(profile?.missing_value_count ?? 0)} missing (
                {(profile?.missing_value_pct ?? 0).toFixed(2)}%)
                {profile?.date_range_start && profile?.date_range_end
                  ? ` · ${profile.date_range_start} to ${profile.date_range_end}`
                  : ""}
              </p>
            </div>
          </div>

          {(profile?.warnings.length ?? 0) > 0 ? (
            <div className="space-y-1 rounded-card border border-warning-border bg-warning-soft px-3 py-2">
              {profile?.warnings.map((warning) => (
                <p key={warning} className="text-caption text-warning">
                  {warning}
                </p>
              ))}
            </div>
          ) : null}

          <div className="flex items-center border-b border-border text-caption font-medium">
            <button
              type="button"
              onClick={() => setActiveTab("mapping")}
              className={cn(
                "px-3 py-1.5 border-b-2 transition-colors",
                activeTab === "mapping"
                  ? "border-accent text-accent font-semibold"
                  : "border-transparent text-text-muted hover:text-text-primary"
              )}
            >
              Column Mapping & Frequency
            </button>
            <button
              type="button"
              onClick={() => setActiveTab("profiling")}
              className={cn(
                "px-3 py-1.5 border-b-2 transition-colors flex items-center gap-1.5",
                activeTab === "profiling"
                  ? "border-accent text-accent font-semibold"
                  : "border-transparent text-text-muted hover:text-text-primary"
              )}
            >
              Detailed Column Profiling
              <span className="rounded-chip bg-surface-muted px-1.5 py-0.5 text-micro font-normal">
                {profile?.columns.length ?? 0}
              </span>
            </button>
            <button
              type="button"
              onClick={() => setActiveTab("preview")}
              className={cn(
                "px-3 py-1.5 border-b-2 transition-colors",
                activeTab === "preview"
                  ? "border-accent text-accent font-semibold"
                  : "border-transparent text-text-muted hover:text-text-primary"
              )}
            >
              Data Preview
            </button>
          </div>

          {activeTab === "mapping" && (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Field
                label="Time column"
                required
                hint={
                  profile?.time_column_suggestions[0]
                    ? `Detected: ${profile.time_column_suggestions[0].reason}`
                    : undefined
                }
              >
                <ColumnSelect
                  value={timeColumn}
                  onChange={setTimeColumn}
                  options={(profile?.columns ?? [])
                    .filter((column) => column.is_date_candidate || column.kind === "date")
                    .map((column) => column.name)}
                  fallback={(profile?.columns ?? []).map((column) => column.name)}
                />
              </Field>

              <Field label="Forecast target" required>
                <ColumnSelect
                  value={targetColumn}
                  onChange={setTargetColumn}
                  options={(profile?.columns ?? [])
                    .filter((column) => column.is_target_candidate)
                    .map((column) => column.name)}
                  fallback={(profile?.columns ?? [])
                    .filter((column) => column.kind === "numeric")
                    .map((column) => column.name)}
                />
              </Field>

              <Field label="Frequency" required>
                <Select value={frequency} onChange={setFrequency} options={FREQUENCIES} />
              </Field>

              <Field
                label="Date order"
                hint={
                  ambiguousDates
                    ? "This file reads the same either way — pick the one it was written in."
                    : "Read from the data."
                }
              >
                <Select
                  value={dateOrder}
                  onChange={(next) => {
                    const order = next as DateOrder;
                    setDateOrder(order);
                    if (pendingFile) {
                      uploadMutation.mutate(
                        { file: pendingFile, dateOrder: order },
                        {
                          onSuccess: (response) => {
                            setResult(response);
                            setFrequency(response.profile.detected_frequency ?? frequency);
                          },
                        },
                      );
                    }
                  }}
                  options={DATE_ORDERS}
                />
              </Field>

              <Field label="Horizon (periods)" required>
                <Input
                  type="number"
                  min={1}
                  max={365}
                  value={horizon}
                  onChange={(event) => setHorizon(Number(event.target.value) || 1)}
                />
              </Field>
            </div>
          )}

          {activeTab === "mapping" && (
            <div className="space-y-3">
              {proposal ? <ProposalNote proposal={proposal} /> : null}

              <Field
                label="Repeated dates"
                hint={
                  proposal?.requires_aggregation_choice && !aggregation
                    ? "Several rows share a date for the same series — choose how to combine them."
                    : "How to combine rows that share a date"
                }
              >
                <Select
                  value={aggregation ?? ""}
                  onChange={(next) => setAggregation(next || null)}
                  placeholder="Choose when you run a forecast"
                  options={AGGREGATIONS}
                />
              </Field>

              <ColumnToggles
                label="One series per"
                hint={`The columns whose combination makes one row per period, outermost first — up to ${maxDepth}`}
                options={keyChoices}
                selected={seriesKeys}
                onChange={setSeriesKeys}
                limit={maxDepth}
                ordered
              />

              <ColumnToggles
                label="Drivers"
                hint={`Numeric columns to test as leading indicators — up to ${maxDrivers}`}
                options={driverChoices}
                selected={drivers}
                onChange={setDrivers}
                limit={maxDrivers}
              />

              {timeColumn && targetColumn ? (
                <p className="rounded-card border border-border bg-surface-muted px-3 py-2 text-caption text-text-secondary">
                  Next time a file with these same columns is uploaded, it is mapped this way
                  without asking: dates from {timeColumn}, forecasting {targetColumn}
                  {seriesKeys.length > 0 ? `, one series per ${seriesKeys.join(", then ")}` : ""}
                  {drivers.length > 0 ? `, with ${drivers.join(", ")} as drivers` : ""}
                  {aggregation ? `, repeated dates combined by ${aggregation}` : ""}. New
                  forecasts start from these choices and any of them can be changed per run.
                </p>
              ) : null}
            </div>
          )}

          {activeTab === "profiling" && (
            <div>
              <p className="mb-1.5 text-caption font-medium text-text-secondary">
                Column Profile Breakdown
              </p>
              <div className="scroll-thin max-h-[220px] overflow-auto rounded-card border border-border">
                <table className="w-full border-collapse text-left text-caption">
                  <thead className="sticky top-0 bg-surface-muted text-text-muted font-medium border-b border-border">
                    <tr>
                      <th className="px-2.5 py-1.5">Column name</th>
                      <th className="px-2.5 py-1.5">Kind & Role</th>
                      <th className="px-2.5 py-1.5">Nulls / Missing</th>
                      <th className="px-2.5 py-1.5">Distinct</th>
                      <th className="px-2.5 py-1.5">Min – Max Range</th>
                      <th className="px-2.5 py-1.5">Detection reason</th>
                      <th className="px-2.5 py-1.5">Sample values</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(profile?.columns ?? []).map((col) => {
                      const totalRows = profile?.row_count ?? 1;
                      const nullPct = ((col.null_count / Math.max(totalRows, 1)) * 100).toFixed(1);
                      return (
                        <tr key={col.name} className="border-t border-border hover:bg-surface-muted/50">
                          <td className="px-2.5 py-1.5 font-medium text-text-primary whitespace-nowrap">
                            {col.name}
                            {col.name === timeColumn && (
                              <span className="ml-1.5 rounded-chip bg-accent-soft text-accent px-1 text-micro font-semibold">
                                Time
                              </span>
                            )}
                            {col.name === targetColumn && (
                              <span className="ml-1.5 rounded-chip bg-positive-soft text-positive px-1 text-micro font-semibold">
                                Target
                              </span>
                            )}
                          </td>
                          <td className="px-2.5 py-1.5 whitespace-nowrap">
                            <span className="capitalize text-text-secondary font-mono text-micro bg-surface-muted border border-border px-1.5 py-0.5 rounded-chip">
                              {col.kind} · {col.role}
                            </span>
                            {col.parsed_as ? (
                              <span
                                className="ml-1.5 font-mono text-micro text-accent bg-accent-soft border border-accent-border px-1.5 py-0.5 rounded-chip"
                                title={`Read as ${col.parsed_as}`}
                              >
                                {col.parsed_as}
                              </span>
                            ) : null}
                          </td>
                          <td className="px-2.5 py-1.5 whitespace-nowrap text-text-muted">
                            {col.null_count > 0 ? (
                              <span className="text-warning font-medium">
                                {col.null_count} ({nullPct}%)
                              </span>
                            ) : (
                              "0 (0%)"
                            )}
                          </td>
                          <td className="px-2.5 py-1.5 whitespace-nowrap font-mono text-micro text-text-secondary">
                            {formatInteger(col.distinct_count)}
                          </td>
                          <td className="px-2.5 py-1.5 whitespace-nowrap font-mono text-micro text-text-muted truncate max-w-[140px]">
                            {col.min_value && col.max_value
                              ? `${col.min_value} … ${col.max_value}`
                              : col.min_value ?? col.max_value ?? "—"}
                          </td>
                          <td className="px-2.5 py-1.5 text-text-muted max-w-[160px] truncate" title={col.reason}>
                            {col.reason || "Standard measure"}
                          </td>
                          <td className="px-2.5 py-1.5 font-mono text-micro text-text-muted truncate max-w-[150px]" title={col.sample_values?.join(", ")}>
                            {col.sample_values && col.sample_values.length > 0
                              ? col.sample_values.slice(0, 3).join(", ")
                              : "—"}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {activeTab === "preview" && (profile?.preview_rows.length ?? 0) > 0 && (
            <div>
              <p className="mb-1.5 text-caption font-medium text-text-secondary">First 6 Rows Preview</p>
              <div className="scroll-thin max-h-[220px] overflow-auto rounded-card border border-border">
                <table className="w-full border-collapse">
                  <thead className="sticky top-0 bg-surface-muted">
                    <tr>
                      {(profile?.columns ?? []).map((column) => (
                        <th
                          key={column.name}
                          className="table-header whitespace-nowrap px-2.5 py-1.5 text-left font-medium"
                        >
                          {column.name}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {(profile?.preview_rows ?? []).slice(0, 6).map((row, index) => (
                      <tr key={index} className="border-t border-border">
                        {(profile?.columns ?? []).map((column) => (
                          <td
                            key={column.name}
                            className="whitespace-nowrap px-2.5 py-1 text-caption text-text-secondary"
                          >
                            {row[column.name] ?? "—"}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          <InlineError message={failure ?? undefined} />
        </div>
      )}
    </Modal>
  );
}

function ProposalNote({ proposal }: { proposal: MappingProposal }) {
  const confidence = Math.round(proposal.confidence * 100);
  const summary =
    proposal.source === "remembered"
      ? "Mapped like an earlier upload with the same columns."
      : proposal.source === "override"
        ? "Mapped as it was last confirmed."
        : `Proposed from the data, ${confidence}% confident${
            proposal.needs_confirmation ? " — check it before continuing" : ""
          }.`;

  return (
    <div
      className={cn(
        "rounded-card border px-3 py-2",
        proposal.needs_confirmation
          ? "border-warning-border bg-warning-soft"
          : "border-border bg-surface-muted",
      )}
    >
      <p className="text-caption text-text-secondary">
        {summary}
        {proposal.series_count > 1
          ? ` ${proposal.series_count.toLocaleString()} series in this file.`
          : ""}
      </p>
      {proposal.warnings.map((warning) => (
        <p key={warning.code} className="mt-1 text-caption text-warning">
          {warning.message}
        </p>
      ))}
    </div>
  );
}

function ColumnToggles({
  label,
  hint,
  options,
  selected,
  onChange,
  ordered = false,
  limit,
}: {
  label: string;
  hint: string;
  options: string[];
  selected: string[];
  onChange: (next: string[]) => void;
  ordered?: boolean;
  limit?: number;
}) {
  const full = limit !== undefined && selected.length >= limit;

  return (
    <Field label={label} hint={hint}>
      {options.length === 0 ? (
        <p className="text-caption text-text-muted">No columns fit this role.</p>
      ) : (
        <div className="flex flex-wrap gap-1.5">
          {options.map((name) => {
            const position = selected.indexOf(name);
            const chosen = position >= 0;
            return (
              <button
                key={name}
                type="button"
                aria-pressed={chosen}
                disabled={full && !chosen}
                title={full && !chosen ? `At most ${limit} — remove one to choose this` : undefined}
                onClick={() =>
                  onChange(chosen ? selected.filter((item) => item !== name) : [...selected, name])
                }
                className={cn(
                  "rounded-button border px-2 py-1 text-caption transition-colors disabled:cursor-not-allowed disabled:opacity-50",
                  chosen
                    ? "border-accent bg-accent-soft text-accent"
                    : "border-border text-text-secondary hover:border-border-strong",
                )}
              >
                {ordered && chosen ? `${position + 1}. ${name}` : name}
              </button>
            );
          })}
        </div>
      )}
    </Field>
  );
}

function FlowSteps({ current }: { current: 1 | 2 }) {
  const steps = ["Choose a file", "Map the columns", "Run the forecast"];

  return (
    <ol className="mb-4 flex items-center gap-2">
      {steps.map((label, index) => {
        const step = index + 1;
        const done = step < current;
        const active = step === current;

        return (
          <li key={label} className={cn("flex min-w-0 items-center gap-2", active ? "flex-1" : "flex-none sm:flex-1")}>
            <span
              className={cn(
                "flex h-5 w-5 shrink-0 items-center justify-center rounded-input text-micro font-semibold",
                done
                  ? "border border-positive-border bg-positive-soft text-positive"
                  : active
                    ? "bg-accent text-on-accent"
                    : "border border-border bg-surface text-text-muted",
              )}
              aria-hidden
            >
              {step}
            </span>
            <span
              className={cn(
                "truncate text-caption",
                active ? "font-medium text-text-primary" : "sr-only text-text-muted sm:not-sr-only",
              )}
            >
              {label}
            </span>
            {step < steps.length ? (
              <span className="hidden h-px flex-1 bg-border sm:block" aria-hidden />
            ) : null}
          </li>
        );
      })}
    </ol>
  );
}

function ColumnSelect({
  value,
  onChange,
  options,
  fallback,
}: {
  value: string;
  onChange: (next: string) => void;
  options: string[];
  fallback: string[];
}) {


  const choices = options.length > 0 ? options : fallback;

  return (
    <Select
      value={value}
      onChange={onChange}
      placeholder="Select a column…"
      options={choices.map((name) => ({ value: name, label: name }))}
    />
  );
}
