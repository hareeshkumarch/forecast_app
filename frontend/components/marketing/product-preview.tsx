"use client";

import dynamic from "next/dynamic";
import { useMemo } from "react";

import type { ChartOption } from "@/components/charts/echart";
import { axisLabel, axisLine, chartColors, splitLine, tooltipStyle } from "@/lib/chart-theme";
import { useThemeRevision } from "@/stores/prefs-store";

const EChart = dynamic(() => import("@/components/charts/echart").then((module) => module.EChart), { ssr: false });

function previewOption(): ChartOption {
  const colors = chartColors();
  return {
    animation: false,
    grid: { left: 4, right: 12, top: 12, bottom: 4, containLabel: true },
    tooltip: { ...tooltipStyle(colors), trigger: "axis", confine: true },
    xAxis: {
      type: "category",
      data: ["Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
      boundaryGap: false,
      axisLine: axisLine(colors),
      axisTick: { show: false },
      axisLabel: { ...axisLabel(colors), hideOverlap: true },
    },
    yAxis: {
      type: "value",
      min: 800,
      max: 1_600,
      interval: 200,
      axisLabel: { ...axisLabel(colors), formatter: "{value}" },
      splitLine: splitLine(colors),
    },
    series: [
      {
        name: "Actual",
        type: "line",
        data: [930, 1_080, 1_040, 1_260, null, null, null],
        symbol: "none",
        lineStyle: { width: 2, color: colors.navy },
        itemStyle: { color: colors.navy },
      },
      {
        name: "Forecast",
        type: "line",
        data: [null, null, null, 1_260, 1_380, 1_310, 1_500],
        symbol: "none",
        lineStyle: { width: 2, color: colors.accent, type: "dashed" },
        itemStyle: { color: colors.accent },
      },
    ],
  };
}

export function ProductPreview() {
  const revision = useThemeRevision();
  const option = useMemo(previewOption, [revision]);

  return (
    <figure className="overflow-hidden rounded-panel border border-border bg-surface">
      <figcaption className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-3 py-2.5 sm:px-5">
        <span className="text-meta font-semibold text-text-primary">Workspace preview</span>
        <span className="text-caption text-text-secondary">Sample data</span>
      </figcaption>
      <div className="space-y-3 p-3 sm:p-5">
        <dl className="grid grid-cols-2 gap-2 sm:gap-3">
          <div className="rounded-card border border-border-strong bg-canvas p-2.5 sm:p-3">
            <dt className="text-caption text-text-secondary">Forecast · Oct–Dec</dt>
            <dd className="mt-1 text-title font-semibold text-text-primary num">4,190 <span className="text-caption font-normal text-text-secondary">units</span></dd>
          </div>
          <div className="rounded-card border border-border bg-canvas p-2.5 sm:p-3">
            <dt className="text-caption text-text-secondary">Actual · Sep</dt>
            <dd className="mt-1 text-title font-semibold text-text-primary num">1,260 <span className="text-caption font-normal text-text-secondary">units</span></dd>
          </div>
        </dl>
        <div className="rounded-card border border-border p-3">
          <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
            <p className="text-meta font-semibold text-text-primary">Forecast vs Actual</p>
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-caption text-text-secondary" aria-hidden>
              <span className="inline-flex items-center gap-1.5"><span className="w-3 border-t-2 border-navy" />Actual</span>
              <span className="inline-flex items-center gap-1.5"><span className="w-3 border-t-2 border-dashed border-accent" />Forecast</span>
            </div>
          </div>
          <div className="mt-1 h-36 sm:h-48">
            <EChart option={option} ariaLabel="Sample demand in units. Actuals rise from 930 in June to 1,260 in September. Forecasts are 1,380 in October, 1,310 in November, and 1,500 in December." fill />
          </div>
        </div>
      </div>
    </figure>
  );
}
