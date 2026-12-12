"use client";

import type { EChartsOption } from "echarts";
import { BarChart, type BarSeriesOption } from "echarts/charts";
import { LineChart, type LineSeriesOption } from "echarts/charts";
import { PieChart, type PieSeriesOption } from "echarts/charts";
import type { HeatmapSeriesOption, ScatterSeriesOption } from "echarts/charts";
import {
  DataZoomComponent,
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  TooltipComponent,
} from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import ReactEChartsCore from "echarts-for-react/lib/core";
import { Maximize2 } from "lucide-react";
import { memo, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";

import { Modal } from "@/components/ui/modal";
import { IconButton } from "@/components/ui/primitives";
import { cn } from "@/lib/utils";

echarts.use([
  LineChart,
  BarChart,
  PieChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  MarkLineComponent,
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

type ChartProps = {
  option: ChartOption;
  className?: string;
  ariaLabel: string;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  onEvents?: Record<string, (params: any) => void>;
  fill?: boolean;
  enlarge?: string;
  defer?: boolean;
};

const reducedMotion = typeof window === "undefined" ? null : window.matchMedia?.("(prefers-reduced-motion: reduce)");
const prefersReducedMotion = () => reducedMotion?.matches ?? false;

function subscribeToMotion(update: () => void) {
  reducedMotion?.addEventListener("change", update);
  return () => reducedMotion?.removeEventListener("change", update);
}

const ChartCanvas = memo(function ChartCanvas({
  option, onEvents, defer,
}: Pick<ChartProps, "option" | "onEvents" | "defer">) {
  const container = useRef<HTMLDivElement>(null);
  const [ready, setReady] = useState(!defer);
  const reduce = useSyncExternalStore(subscribeToMotion, prefersReducedMotion, prefersReducedMotion);
  const settings = useMemo(() => reduce ? { ...option, animation: false } : option, [option, reduce]);

  useEffect(() => {
    const node = container.current;
    if (ready || !node) return;
    if (!defer || typeof IntersectionObserver === "undefined") {
      setReady(true);
      return;
    }
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) {
        observer.disconnect();
        setReady(true);
      }
    }, { root: node.closest(".workspace"), rootMargin: "96px 0px" });
    observer.observe(node);
    return () => observer.disconnect();
  }, [ready, defer]);

  return (
    <div ref={container} className="size-full">
      {ready && (
        <ReactEChartsCore
          echarts={echarts}
          option={settings}
          style={{ height: "100%", width: "100%" }}
          opts={{ renderer: "canvas" }}
          onEvents={onEvents}
          notMerge
          lazyUpdate
        />
      )}
    </div>
  );
});

export function EChart({
  option,
  className,
  ariaLabel,
  onEvents,
  fill = false,
  enlarge,
  defer,
}: ChartProps) {
  const [open, setOpen] = useState(false);
  const chart = <ChartCanvas option={option} onEvents={onEvents} defer={defer} />;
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
