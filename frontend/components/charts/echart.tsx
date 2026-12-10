"use client";

import type { EChartsOption } from "echarts";
import { BarChart, type BarSeriesOption } from "echarts/charts";
import { LineChart, type LineSeriesOption } from "echarts/charts";
import { PieChart, type PieSeriesOption } from "echarts/charts";
import { HeatmapChart, type HeatmapSeriesOption } from "echarts/charts";
import { ScatterChart, type ScatterSeriesOption } from "echarts/charts";
import {
  DataZoomComponent,
  GridComponent,
  LegendComponent,
  MarkAreaComponent,
  MarkLineComponent,
  MarkPointComponent,
  TooltipComponent,
  VisualMapComponent,
} from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import ReactEChartsCore from "echarts-for-react/lib/core";
import { Maximize2 } from "lucide-react";
import { useState } from "react";

import { Modal } from "@/components/ui/modal";
import { IconButton } from "@/components/ui/primitives";
import { cn } from "@/lib/utils";

echarts.use([
  LineChart,
  BarChart,
  PieChart,
  HeatmapChart,
  ScatterChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  MarkLineComponent,
  MarkAreaComponent,
  MarkPointComponent,
  VisualMapComponent,

  DataZoomComponent,
  CanvasRenderer,
]);

export type ChartOption = echarts.ComposeOption<
  | LineSeriesOption
  | BarSeriesOption
  | PieSeriesOption
  | HeatmapSeriesOption
  | ScatterSeriesOption
> &
  EChartsOption;

export function EChart({
  option,
  className,
  ariaLabel,
  onEvents,
  fill = false,
  enlarge,
}: {
  option: ChartOption;
  className?: string;
  ariaLabel: string;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  onEvents?: Record<string, (params: any) => void>;
  fill?: boolean;
  enlarge?: string;
}) {
  const [open, setOpen] = useState(false);

  const chart = (
    <ReactEChartsCore
      echarts={echarts}
      option={option}
      style={{ height: "100%", width: "100%" }}
      opts={{ renderer: "canvas" }}
      onEvents={onEvents}
      notMerge
      lazyUpdate
    />
  );
  const sizing = fill ? "h-full w-full" : "chart-box w-full";

  if (!enlarge) {
    return (
      <div className={cn(sizing, className)} role="img" aria-label={ariaLabel}>
        {chart}
      </div>
    );
  }

  return (
    <div className={cn("group relative", sizing, className)}>
      <div
        className="size-full cursor-zoom-in"
        role="img"
        aria-label={ariaLabel}
        onClick={() => setOpen(true)}
      >
        {chart}
      </div>
      <IconButton
        label={`Enlarge ${enlarge.toLowerCase()}`}
        icon={Maximize2}
        onClick={() => setOpen(true)}
        className="absolute right-1 top-1 bg-surface/80 opacity-0 backdrop-blur-sm transition-opacity focus-visible:opacity-100 group-hover:opacity-100"
      />
      <Modal open={open} onClose={() => setOpen(false)} title={enlarge} size="xl">
        <div className="h-[min(60vh,480px)]">
          <EChart option={option} ariaLabel={`${ariaLabel}, enlarged`} fill />
        </div>
      </Modal>
    </div>
  );
}
