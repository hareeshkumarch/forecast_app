"use client";

import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { Database, FileSpreadsheet, Grid3x3, History, MoreHorizontal, Plus, Search, Trash2 } from "lucide-react";
import { useState } from "react";

import { CoverageModal } from "@/components/datasets/coverage-modal";
import { VersionsModal } from "@/components/datasets/versions-modal";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorState,
  IconButton,
  Input,
  MENU_CONTENT,
  MENU_ITEM,
  Skeleton,
} from "@/components/ui/primitives";
import { RefreshButton } from "@/components/ui/refresh-button";
import { Select } from "@/components/ui/select";
import { SortableHeader, type SortState } from "@/components/ui/sortable-header";
import { useApiFeatures, useDatasets, useDeleteDataset } from "@/hooks/use-dashboard";
import { useDebounced } from "@/hooks/use-debounced";
import { pageRange, usePageInRange } from "@/hooks/use-paged";
import { datasetDependents, type DatasetDependents } from "@/lib/api";
import { formatBytes, formatDateRange, formatRelativeTime, humanizeKey } from "@/lib/format";
import { labelGranularity } from "@/lib/periods";
import { cn } from "@/lib/utils";
import { confirm } from "@/stores/confirm-store";
import { useUiStore } from "@/stores/ui-store";
import type { Dataset, DatasetSort } from "@/types/api";

type SortColumn = "name" | "row_count" | "file_size_bytes" | "created_at";

const PAGE_SIZE = 25;

const SORT_KEY: Record<SortColumn, { asc: DatasetSort; desc: DatasetSort }> = {
  name: { asc: "name", desc: "name_desc" },
  row_count: { asc: "rows_asc", desc: "rows" },
  file_size_bytes: { asc: "size_asc", desc: "size" },
  created_at: { asc: "oldest", desc: "newest" },
};

const SORT_CHOICES = [
  { key: "created_at", direction: "desc", label: "Newest first" },
  { key: "created_at", direction: "asc", label: "Oldest first" },
  { key: "name", direction: "asc", label: "Name A–Z" },
  { key: "name", direction: "desc", label: "Name Z–A" },
  { key: "row_count", direction: "desc", label: "Most rows" },
  { key: "row_count", direction: "asc", label: "Fewest rows" },
  { key: "file_size_bytes", direction: "desc", label: "Largest files" },
  { key: "file_size_bytes", direction: "asc", label: "Smallest files" },
] satisfies (SortState<SortColumn> & { label: string })[];

const MOBILE_SORT = SORT_CHOICES.map(({ key, direction, label }) => ({ value: SORT_KEY[key][direction], label }));

const STATUS_TONE: Record<Dataset["status"], "positive" | "warning" | "negative" | "neutral"> = {
  ready: "positive",
  profiling: "warning",
  uploaded: "neutral",
  failed: "negative",
};

export function DatasetsWorkspace() {
  const remove = useDeleteDataset();
  const openModal = useUiStore((state) => state.openModal);

  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<SortState<SortColumn>>({
    key: "created_at",
    direction: "desc",
  });
  const [page, setPage] = useState(0);
  const [inspecting, setInspecting] = useState<Dataset | null>(null);
  const [tracing, setTracing] = useState<Dataset | null>(null);
  const features = useApiFeatures();
  const search = useDebounced(query, 250);

  const {
    data,
    isLoading,
    isError,
    error,
    refetch,
    isFetching,
    dataUpdatedAt,
    isPlaceholderData,
  } = useDatasets({
    search: search.trim() || undefined,
    sort: SORT_KEY[sort.key][sort.direction],
    limit: PAGE_SIZE,
    offset: page * PAGE_SIZE,
  });

  function change<T>(set: (value: T) => void) {
    return (value: T) => {
      set(value);
      setPage(0);
    };
  }

  function toggle(key: SortColumn) {
    setSort((current) =>
      current.key === key
        ? { key, direction: current.direction === "asc" ? "desc" : "asc" }
        : { key, direction: "desc" },
    );
    setPage(0);
  }

  const sorted = data?.rows ?? [];
  const total = data?.total ?? 0;
  const showing = data ? pageRange(data.offset, sorted.length, total) : "";

  usePageInRange({
    page,
    pageSize: PAGE_SIZE,
    total: data?.total,
    rows: sorted.length,
    settled: !isFetching && !isPlaceholderData,
    onChange: setPage,
  });

  async function handleRemove(dataset: Dataset) {
    const confirmed = await confirm({
      title: "Delete this dataset?",
      message: `"${dataset.name}" will be deleted along with the uploaded file.`,
      confirmLabel: "Delete dataset",
    });
    if (!confirmed) return;
    remove.mutate(
      { id: dataset.id },
      {
        onError: async (error) => {
          const dependents = datasetDependents(error);
          if (!dependents) return;
          const alsoDelete = await confirm({
            title: "Delete its forecasts too?",
            message: describeDependents(dataset.name, dependents),
            confirmLabel: "Delete dataset and forecasts",
          });
          if (alsoDelete) remove.mutate({ id: dataset.id, confirm: true });
        },
      },
    );
  }

  return (
    <main
      id="main-content"
      className="scroll-thin min-w-0 flex-1 overflow-y-auto bg-canvas px-4 py-4 sm:px-6 sm:py-5"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-heading font-semibold tracking-[-0.015em] text-text-primary">Data</h1>
          <p className="mt-0.5 text-meta text-text-secondary">
            Everything you have uploaded, and what each file holds.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <RefreshButton
            updatedAt={dataUpdatedAt}
            isFetching={isFetching}
            onRefresh={() => void refetch()}
          />
          <Button variant="primary" icon={Plus} onClick={() => openModal("upload-dataset")}>
            Upload data
          </Button>
        </div>
      </div>

      <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
        {[
          ["Files", total.toLocaleString()],
          ["Ready to forecast", (data?.ready ?? 0).toLocaleString()],
          ["Rows held", (data?.row_count ?? 0).toLocaleString()],
          ["On disk", formatBytes(data?.file_size_bytes ?? 0)],
        ].map(([label, value]) => (
          <Card key={label} className="p-3.5">
            <p className="text-caption text-text-muted">{label}</p>
            <p className="mt-1 text-kpi font-semibold text-text-primary num">{value}</p>
          </Card>
        ))}
      </div>

      {isLoading ? (
        <div className="mt-4 space-y-2" aria-hidden>
          {Array.from({ length: 6 }).map((_, index) => (
            <Skeleton key={index} className="h-12 w-full" />
          ))}
        </div>
      ) : isError ? (
        <Card className="mt-4">
          <ErrorState error={error} onRetry={() => void refetch()} />
        </Card>
      ) : total === 0 && !search.trim() ? (
        <Card className="mt-4">
          <EmptyState
            icon={Database}
            title="Nothing uploaded yet"
            message="A CSV or Excel file with a date column and a number to forecast is all it takes."
            action={
              <Button variant="primary" onClick={() => openModal("upload-dataset")}>
                Upload your first file
              </Button>
            }
          />
        </Card>
      ) : (
        <Card className="mt-4 overflow-hidden">
          <div className="grid gap-2 border-b border-border p-3 sm:grid-cols-2 lg:grid-cols-1">
            <div className="relative max-w-sm">
              <Search
                className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-text-muted"
                aria-hidden
              />
              <Input
                value={query}
                onChange={(event) => change(setQuery)(event.target.value)}
                placeholder="Search by name, file or column"
                aria-label="Search data"
                className="pl-8"
              />
            </div>
            <div className="lg:hidden">
              <Select
                label="Sort data"
                options={MOBILE_SORT}
                value={SORT_KEY[sort.key][sort.direction]}
                onChange={(value) => {
                  const choice = SORT_CHOICES.find(({ key, direction }) => SORT_KEY[key][direction] === value);
                  if (choice) change(setSort)({ key: choice.key, direction: choice.direction });
                }}
              />
            </div>
          </div>

          <div className="scroll-thin relative overflow-x-auto">
            <table
              className={cn(
                "w-full table-fixed border-collapse text-meta lg:table-auto",
                isPlaceholderData && "opacity-60 transition-opacity",
              )}
            >
              <thead>
                <tr className="border-b border-border">
                  <SortableHeader label="Name" sortKey="name" sort={sort} onToggle={toggle} />
                  <th scope="col" className="table-header hidden px-3 pb-1.5 text-left font-medium lg:table-cell">
                    Forecasting
                  </th>
                  <th scope="col" className="table-header hidden px-3 pb-1.5 text-left font-medium lg:table-cell">
                    Covers
                  </th>
                  <SortableHeader
                    label="Rows"
                    sortKey="row_count"
                    sort={sort}
                    onToggle={toggle}
                    align="right"
                    className="hidden text-right lg:table-cell"
                  />
                  <SortableHeader
                    label="Size"
                    sortKey="file_size_bytes"
                    sort={sort}
                    onToggle={toggle}
                    align="right"
                    className="hidden text-right lg:table-cell"
                  />
                  <SortableHeader
                    label="Uploaded"
                    sortKey="created_at"
                    sort={sort}
                    onToggle={toggle}
                    align="right"
                    className="hidden text-right lg:table-cell"
                  />
                  <th scope="col" className="table-header w-16 px-3 pb-1.5 text-right font-medium xl:w-auto">
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {sorted.map((dataset) => (
                  <tr
                    key={dataset.id}
                    className="border-b border-border last:border-0 transition-colors duration-fast hover:bg-surface-muted"
                  >
                    <td className="px-3 py-2.5 align-top lg:align-middle">
                      <div className="flex items-start gap-2">
                        <FileSpreadsheet
                          className="mt-0.5 h-3.5 w-3.5 shrink-0 text-text-muted"
                          aria-hidden
                        />
                        <div className="min-w-0">
                          <p className="break-words font-medium text-text-primary lg:truncate">{dataset.name}</p>
                          {dataset.original_filename ? (
                            <p className="hidden truncate text-caption text-text-muted lg:block">
                              {dataset.original_filename}
                            </p>
                          ) : null}
                          <Badge tone={STATUS_TONE[dataset.status]} className="mt-1 lg:hidden">
                            {humanizeKey(dataset.status)}
                          </Badge>
                          <details className="mt-1 text-caption lg:hidden">
                            <summary className="cursor-pointer py-2 text-text-secondary">Details</summary>
                            <dl className="space-y-2 break-words pb-1 text-text-primary">
                              {[
                                ["File", dataset.original_filename || "—"],
                                ["Forecasting", [dataset.target_column, dataset.frequency && humanizeKey(dataset.frequency)].filter(Boolean).join(" · ") || "Not configured"],
                                ["Covers", formatDateRange(dataset.date_range_start, dataset.date_range_end, labelGranularity(dataset.frequency))],
                                ["Rows", dataset.row_count.toLocaleString()],
                                ["Size", formatBytes(dataset.file_size_bytes)],
                                ["Uploaded", formatRelativeTime(dataset.created_at)],
                              ].map(([label, value]) => (
                                <div key={label}>
                                  <dt className="text-text-muted">{label}</dt>
                                  <dd>{value}</dd>
                                </div>
                              ))}
                            </dl>
                          </details>
                        </div>
                        {dataset.status !== "ready" ? (
                          <Badge tone={STATUS_TONE[dataset.status]} className="hidden lg:inline-flex">
                            {humanizeKey(dataset.status)}
                          </Badge>
                        ) : null}
                      </div>
                    </td>

                    <td className="hidden px-3 py-2.5 text-text-secondary lg:table-cell">
                      {dataset.target_column ? (
                        <>
                          <span className="text-text-primary">{dataset.target_column}</span>
                          {dataset.frequency ? (
                            <span className="text-text-muted">
                              {" · "}
                              {humanizeKey(dataset.frequency)}
                            </span>
                          ) : null}
                        </>
                      ) : (
                        <span className="text-text-muted">Not configured</span>
                      )}
                    </td>

                    <td className="hidden px-3 py-2.5 text-text-secondary lg:table-cell">
                      {formatDateRange(
                        dataset.date_range_start,
                        dataset.date_range_end,
                        labelGranularity(dataset.frequency),
                      )}
                    </td>
                    <td className="hidden px-3 py-2.5 text-right num text-text-primary lg:table-cell">
                      {dataset.row_count.toLocaleString()}
                    </td>
                    <td className="hidden px-3 py-2.5 text-right num text-text-secondary lg:table-cell">
                      {formatBytes(dataset.file_size_bytes)}
                    </td>
                    <td className="hidden px-3 py-2.5 text-right text-text-muted lg:table-cell">
                      {formatRelativeTime(dataset.created_at)}
                    </td>

                    <td className="px-2 py-2.5 text-right align-top lg:px-3 lg:align-middle">
                      <DatasetActions
                        dataset={dataset}
                        hasCoverage={features.datasetCoverage}
                        removing={remove.isPending}
                        onCoverage={() => setInspecting(dataset)}
                        onVersions={() => setTracing(dataset)}
                        onForecast={() => openModal("configure-forecast", dataset.id)}
                        onRemove={() => void handleRemove(dataset)}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {sorted.length === 0 ? (
            <EmptyState
              icon={Search}
              title="Nothing matches that"
              message={`No file mentions "${query.trim()}".`}
            />
          ) : total > PAGE_SIZE ? (
            <div className="flex items-center justify-between gap-3 border-t border-border px-4 py-2.5">
              <p className="text-caption text-text-muted num">{showing}</p>
              <div className="flex items-center gap-1.5">
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={page === 0}
                  onClick={() => setPage((current) => Math.max(0, current - 1))}
                >
                  Previous
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={(page + 1) * PAGE_SIZE >= total}
                  onClick={() => setPage((current) => current + 1)}
                >
                  Next
                </Button>
              </div>
            </div>
          ) : null}
        </Card>
      )}

      <CoverageModal dataset={inspecting} onClose={() => setInspecting(null)} />
      <VersionsModal dataset={tracing} onClose={() => setTracing(null)} />
    </main>
  );
}

function DatasetActions({ dataset, hasCoverage, removing, onCoverage, onVersions, onForecast, onRemove }: {
  dataset: Dataset;
  hasCoverage: boolean;
  removing: boolean;
  onCoverage: () => void;
  onVersions: () => void;
  onForecast: () => void;
  onRemove: () => void;
}) {
  const ready = dataset.status === "ready";
  const coverageHint = hasCoverage ? undefined : "Coverage needs a newer backend than the one this is talking to";
  const actions = [
    { label: "Coverage", icon: Grid3x3, disabled: !ready || !hasCoverage, run: onCoverage, hint: coverageHint },
    { label: "Versions", icon: History, disabled: !ready, run: onVersions, hint: undefined },
    { label: "Forecast", icon: Plus, disabled: !ready, run: onForecast, hint: undefined },
  ];

  return (
    <>
      <div className="hidden items-center justify-end gap-1 xl:flex">
        {actions.map(({ label, icon, disabled, run, hint }) => (
          <span key={label} title={hint}>
            <Button type="button" size="sm" variant="ghost" icon={icon} disabled={disabled} onClick={run}>{label}</Button>
          </span>
        ))}
        <IconButton label={`Delete ${dataset.name}`} icon={Trash2} onClick={onRemove} disabled={removing} className="text-text-muted hover:bg-negative-soft hover:text-negative disabled:opacity-50" />
      </div>
      <div className="xl:hidden">
        <DropdownMenu.Root>
          <DropdownMenu.Trigger asChild>
            <IconButton label={`Actions for ${dataset.name}`} icon={MoreHorizontal} />
          </DropdownMenu.Trigger>
          <DropdownMenu.Portal>
            <DropdownMenu.Content align="end" sideOffset={4} className={MENU_CONTENT}>
              {actions.map(({ label, icon: Icon, disabled, run, hint }) => (
                <DropdownMenu.Item key={label} disabled={disabled} onSelect={run} title={hint} className={cn(MENU_ITEM, "min-h-11 fine:min-h-0")}>
                  <Icon className="size-3.5" aria-hidden />{label}
                </DropdownMenu.Item>
              ))}
              <DropdownMenu.Item disabled={removing} onSelect={onRemove} className={cn(MENU_ITEM, "min-h-11 text-negative fine:min-h-0")}>
                <Trash2 className="size-3.5" aria-hidden />Delete dataset
              </DropdownMenu.Item>
            </DropdownMenu.Content>
          </DropdownMenu.Portal>
        </DropdownMenu.Root>
      </div>
    </>
  );
}

function describeDependents(name: string, { forecastRuns, scoredRuns }: DatasetDependents): string {
  const parts = [];
  if (forecastRuns) {
    parts.push(`its ${forecastRuns} forecast ${forecastRuns === 1 ? "run" : "runs"} are deleted with it`);
  }
  if (scoredRuns) {
    parts.push(
      `${scoredRuns} other ${scoredRuns === 1 ? "forecast loses" : "forecasts lose"} the actuals they were scored against`,
    );
  }
  return `If you delete "${name}", ${parts.join(" and ")}. This cannot be undone.`;
}
