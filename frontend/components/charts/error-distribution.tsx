"use client";

import { useMemo } from "react";

import { EChart, type ChartOption } from "@/components/charts/echart";
import {
  axisLabel,
  axisLine,
  chartColors,
  hatchedBar,
  splitLine,
  tooltipHeader,
  tooltipRow,
  tooltipStyle,
} from "@/lib/chart-theme";
import { formatCompact } from "@/lib/format";
import { useThemeRevision } from "@/stores/prefs-store";
import type { ResidualBucket } from "@/types/api";

export function ErrorDistribution({
  buckets,
  currency = true,
}: {
  buckets: ResidualBucket[];
  currency?: boolean;
}) {
  const revision = useThemeRevision();

  const option = useMemo<ChartOption>(() => {
    const colors = chartColors();
    const centres = buckets.map((bucket) => (bucket.start + bucket.end) / 2);

    return {
      grid: { left: 8, right: 12, top: 16, bottom: 8, containLabel: true },
      xAxis: {
        type: "category",
        data: centres.map((value) => formatCompact(value, currency)),
        axisLabel: { ...axisLabel(colors), hideOverlap: true },
        axisLine: axisLine(colors),
        axisTick: { show: false },
        name: "Forecast minus actual",
        nameLocation: "middle",
        nameGap: 26,
        nameTextStyle: { ...axisLabel(colors), fontSize: 10 },
      },
      yAxis: {
        type: "value",
        minInterval: 1,
        splitLine: splitLine(colors),
        axisLabel: axisLabel(colors),
      },
      tooltip: {
        trigger: "item",
        ...tooltipStyle(colors),
        formatter: (params: unknown) => {
          const entry = params as { dataIndex: number };
          const bucket = buckets[entry.dataIndex];
          if (!bucket) return "";
          const span = `${formatCompact(bucket.start, currency)} to ${formatCompact(bucket.end, currency)}`;
          return [
            tooltipHeader(span, colors),
            tooltipRow(
              colors.accent,
              bucket.count === 1 ? "period" : "periods",
              String(bucket.count),
              colors,
            ),
          ].join("");
        },
      },
      series: [
        {
          type: "bar",
          name: "Periods",
          data: buckets.map((bucket) => bucket.count),
          itemStyle: hatchedBar(colors),
          barCategoryGap: "12%",
          markLine: {
            silent: true,
            symbol: "none",
            label: { show: false },
            lineStyle: { color: colors.borderStrong, width: 1 },
            data: [{ xAxis: (buckets.length - 1) / 2 }],
          },
        },
      ],
    } satisfies ChartOption;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [buckets, currency, revision]);

  return (
    <EChart
      option={option}
      enlarge="The shape of the error"
      ariaLabel="How many periods fall into each band of forecast error, centred on zero"
    />
  );
}
