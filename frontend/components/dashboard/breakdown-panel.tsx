"use client";

import { Search } from "lucide-react";
import { useMemo, useState } from "react";

import { EChart, type ChartOption } from "@/components/charts/echart";
import { Panel } from "@/components/ui/panel";
import {
  Badge,
  EmptyState,
  Input,
  Skeleton,
} from "@/components/ui/primitives";
import { useBreakdown } from "@/hooks/use-dashboard";
import {
  type ChartPalette,
  axisLabel,
  categoricalPalette,
  chartColors,
  dashboardBarMotion,
  splitLine,
  tooltipHeader,
  tooltipRow,
  tooltipStyle,
} from "@/lib/chart-theme";
import { formatCompact, formatPercent, formatSignedPercent } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useThemeRevision } from "@/stores/prefs-store";
import type { BreakdownRef, BreakdownRow } from "@/types/api";

const READABLE_SLICES = 7;

const PANEL_ROWS = 8;

const ENLARGED_ROWS = 24;

function rowsShown(total: number): string {
  const count = `${total.toLocaleString()} ${total === 1 ? "value" : "values"}`;
  return total > PANEL_ROWS ? `Top ${PANEL_ROWS} of ${count}` : `${count}, largest first`;
}

export function BreakdownPanel({ breakdown }: { breakdown: BreakdownRef }) {
  const { data, isLoading, isError, error, refetch } = useBreakdown(breakdown.column);
  const rows = data?.rows ?? [];
  const currency = data?.currency ?? true;
  const count = `${rows.length.toLocaleString()} ${rows.length === 1 ? "value" : "values"}`;

  return (
    <Panel
      title={`Forecast by ${breakdown.label}`}
      subtitle={rows.length > 0 ? rowsShown(rows.length) : "Where the forecast comes from"}
      state={{ isLoading, isError, error, refetch: () => void refetch() }}
      isEmpty={rows.length === 0}
      empty={{
        title: `No ${breakdown.label.toLowerCase()} to show`,
        message: "This forecast produced no split for that column.",
      }}
      enlarged={{
        title: `Forecast by ${breakdown.label}`,
        description: `${count} · ${formatCompact(data?.total ?? 0, currency)} in total`,
        content: <Enlarged rows={rows} currency={currency} label={breakdown.label} />,
      }}
      skeleton={
        <div className="space-y-2.5 px-1 pt-2" aria-hidden>
          {Array.from({ length: 5 }).map((_, index) => (
            <Skeleton key={index} className="h-5 w-full" />
          ))}
        </div>
      }
    >
      <BreakdownChart
        rows={rows}
        currency={currency}
        ariaLabel={`Forecast by ${breakdown.label}`}
      />
    </Panel>
  );
}

function BreakdownChart({
  rows,
  currency,
  ariaLabel,
  enlarged = false,
}: {
  rows: BreakdownRow[];
  currency: boolean;
  ariaLabel: string;
  enlarged?: boolean;
}) {
  const revision = useThemeRevision();
  const option = useMemo(
    () => buildOption(rows.slice(0, enlarged ? ENLARGED_ROWS : PANEL_ROWS), currency),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [rows, enlarged, currency, revision],
  );

  return <EChart option={option} defer={!enlarged} ariaLabel={ariaLabel} />;
}

const LEGEND_TEXT = (colors: ChartPalette) => ({
  n: { fontSize: 11, lineHeight: 15, color: colors.textSecondary },
  v: { fontSize: 11, lineHeight: 15, fontWeight: 600, color: colors.textPrimary },
  s: { fontSize: 10, lineHeight: 15, color: colors.textMuted },
});

function rowTooltip(
  row: BreakdownRow | undefined,
  marker: unknown,
  currency: boolean,
  colors: ChartPalette,
): string {
  if (!row) return "";
  return [
    tooltipHeader(row.label, colors),
    tooltipRow(
      typeof marker === "string" ? marker : colors.accent,
      "Forecast",
      formatCompact(row.forecast, currency),
      colors,
    ),
    tooltipRow(colors.textMuted, "Share", formatPercent(row.share, 1), colors),
  ].join("");
}

function buildOption(rows: BreakdownRow[], currency: boolean): ChartOption {
  const colors = chartColors();
  const palette = categoricalPalette(colors);

  if (rows.length <= READABLE_SLICES) {
    const byLabel = new Map(rows.map((row) => [row.label, row]));

    return {
      tooltip: {
        ...tooltipStyle(colors),
        trigger: "item",
        formatter: (params: unknown) => {
          const { name, color } = params as { name: string; color?: unknown };
          return rowTooltip(byLabel.get(name), color, currency, colors);
        },
      },
      legend: {
        orient: "vertical",

        left: "60%",
        top: "middle",
        textStyle: { ...axisLabel(colors), fontSize: 11, rich: LEGEND_TEXT(colors) },
        itemWidth: 8,
        itemHeight: 8,
        itemGap: 9,
        itemStyle: { borderWidth: 0 },

        formatter: (name: string) => {
          const row = byLabel.get(name);
          if (!row) return name;
          return `{n|${name}}\n{v|${formatCompact(row.forecast, currency)}}{s|  ${row.share.toFixed(0)}%}`;
        },
      },
      series: [
        {
          type: "pie",
          animationDuration: 300,
          animationEasing: "cubicOut",
          emphasis: { scaleSize: 4 },
          left: 0,
          top: 0,
          bottom: 0,
          width: "56%",
          radius: ["61%", "88%"],
          center: ["50%", "50%"],
          avoidLabelOverlap: true,
          label: { show: false },
          itemStyle: { borderWidth: 2, borderColor: colors.surface },
          data: rows.map((row, index) => ({
            name: row.label,
            value: Number(row.forecast.toFixed(2)),
            itemStyle: { color: palette[index % palette.length] },
          })),
        },
      ],
    };
  }

  const ordered = [...rows].reverse();
  return {
    grid: { left: 4, right: 16, top: 8, bottom: 4, containLabel: true },
    tooltip: {
      ...tooltipStyle(colors),
      trigger: "axis",
      axisPointer: { type: "shadow" },
      formatter: (params: unknown) => {
        const [first] = (Array.isArray(params) ? params : [params]) as { dataIndex: number }[];
        return first ? rowTooltip(ordered[first.dataIndex], colors.accent, currency, colors) : "";
      },
    },
    xAxis: {
      type: "value",
      axisLabel: { ...axisLabel(colors), formatter: (v: number) => formatCompact(v, currency) },
      splitLine: splitLine(colors),
    },
    yAxis: {
      type: "category",
      data: ordered.map((row) => row.label),
      axisLabel: axisLabel(colors),
      axisLine: { show: false },
      axisTick: { show: false },
    },
    series: [
      {
        type: "bar",
        ...dashboardBarMotion,
        animationDelay: (index) => dashboardBarMotion.animationDelay(ordered.length - 1 - index),
        data: ordered.map((row) => Number(row.forecast.toFixed(2))),
        itemStyle: { color: colors.accent },
        barMaxWidth: 14,
      },
    ],
  };
}

function Enlarged({
  rows,
  currency,
  label,
}: {
  rows: BreakdownRow[];
  currency: boolean;
  label: string;
}) {
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<"forecast" | "change" | "accuracy" | "label">("forecast");

  const shown = useMemo(() => {
    const needle = search.trim().toLowerCase();
    const matched = needle
      ? rows.filter((row) => row.label.toLowerCase().includes(needle))
      : [...rows];

    return matched.sort((a, b) => {
      if (sort === "label") return a.label.localeCompare(b.label);

      const pick = (row: BreakdownRow) =>
        sort === "change" ? row.change : sort === "accuracy" ? row.accuracy : row.forecast;
      const [left, right] = [pick(a), pick(b)];
      if (left === null) return right === null ? 0 : 1;
      if (right === null) return -1;
      return right - left;
    });
  }, [rows, search, sort]);

  const scored = rows.some((row) => row.actual !== null);

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-[180px] flex-1">
          <Search
            className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-text-muted"
            aria-hidden
          />
          <Input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder={`Find a ${label.toLowerCase()}`}
            aria-label={`Find a ${label.toLowerCase()}`}
            className="pl-8"
          />
        </div>
        <div className="flex flex-wrap gap-1">
          {(
            [
              ["forecast", "Largest"],
              ["change", "Fastest moving"],
              ["accuracy", "Least accurate"],
              ["label", "A–Z"],
            ] as const
          ).map(([value, text]) => (
            <button
              key={value}
              type="button"
              onClick={() => setSort(value)}
              aria-pressed={sort === value}
              className={cn(
                "rounded-button border px-2 py-1 text-caption font-medium transition-colors duration-fast",
                sort === value
                  ? "border-accent bg-accent-soft text-accent"
                  : "border-border text-text-secondary hover:bg-surface-muted",
              )}
            >
              {text}
            </button>
          ))}
        </div>
      </div>

      {shown.length === 0 ? (
        <EmptyState title="Nothing matches" message={`No ${label.toLowerCase()} contains “${search}”.`} />
      ) : (
        <>
          <div className="h-[260px]">
            <BreakdownChart
              enlarged
              rows={shown}
              currency={currency}
              ariaLabel={`Forecast by ${label}, enlarged`}
            />
          </div>

          <div className="scroll-thin max-h-[280px] overflow-y-auto rounded-card border border-border">
            <table className="w-full border-collapse text-meta">
              <thead className="sticky top-0 bg-surface">
                <tr className="border-b border-border text-caption text-text-muted">
                  <th className="px-3 py-2 text-left font-medium">{label}</th>
                  <th className="px-3 py-2 text-right font-medium">Forecast</th>
                  <th className="px-3 py-2 text-right font-medium">Share</th>
                  <th className="px-3 py-2 text-right font-medium">Trend</th>
                  {scored ? <th className="px-3 py-2 text-right font-medium">Actual</th> : null}
                  <th className="px-3 py-2 text-right font-medium">Accuracy</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((row) => (
                  <tr key={row.label} className="border-b border-border last:border-0">
                    <td className="max-w-[220px] truncate px-3 py-1.5 text-text-primary">
                      {row.label}
                    </td>
                    <td className="px-3 py-1.5 text-right num text-text-primary">
                      {formatCompact(row.forecast, currency)}
                    </td>
                    <td className="px-3 py-1.5 text-right num text-text-secondary">
                      {formatPercent(row.share, 1)}
                    </td>
                    <td
                      className={cn(
                        "px-3 py-1.5 text-right num",
                        row.change === null
                          ? "text-text-muted"
                          : row.change >= 0
                            ? "text-positive"
                            : "text-negative",
                      )}
                    >
                      {row.change === null ? "—" : formatSignedPercent(row.change)}
                    </td>
                    {scored ? (
                      <td className="px-3 py-1.5 text-right num text-text-primary">
                        {row.actual === null ? "—" : formatCompact(row.actual, currency)}
                      </td>
                    ) : null}
                    <td className="px-3 py-1.5 text-right num text-text-secondary">
                      {row.accuracy_measured && row.accuracy !== null ? (
                        formatPercent(row.accuracy)
                      ) : (
                        <Badge tone="neutral">Estimated</Badge>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <p className="text-caption text-text-muted">
            Showing {shown.length.toLocaleString()} of {rows.length.toLocaleString()}
            {shown.length > ENLARGED_ROWS ? ` — the chart draws the top ${ENLARGED_ROWS}` : ""}.
          </p>
        </>
      )}
    </div>
  );
}
