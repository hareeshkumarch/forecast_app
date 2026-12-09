"use client";

import { formatPercent, formatSignedPercent, humanizeModel } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { ModelKind } from "@/types/api";

export function AccuracyCell({
  value,
  measured,
  model,
  mase,
  shift,
  className,
}: {
  value: number | null;
  measured: boolean;
  model: ModelKind | null;

  mase?: number | null;
  shift?: number | null;
  className?: string;
}) {
  if (value === null) {
    if (mase == null) {
      return <span className={cn("text-text-muted", className)}>—</span>;
    }

    const beatsFree = mase < 1;
    return (
      <span
        className={cn("inline-flex items-center gap-1", className)}
        title={
          beatsFree
            ? `Too little demand to quote an accuracy. Against simply repeating last season it was ${(1 - mase) * 100 > 0 ? `${((1 - mase) * 100).toFixed(0)}% better` : "no better"}.`
            : "Too little demand to quote an accuracy, and it did no better than simply repeating last season."
        }
      >
        <span className={cn("num", beatsFree ? "text-text-secondary" : "text-warning")}>
          {mase.toFixed(2)}×
        </span>
        <span
          aria-label="Compared with repeating last season"
          className="border border-border px-1 text-tag font-medium uppercase tracking-[0.04em] text-text-muted"
        >
          vs naive
        </span>
      </span>
    );
  }

  const title = measured
    ? `Backtested on this segment${model ? ` with ${humanizeModel(model)}` : ""}, ` +
      `before it was reconciled with the total${describeShift(shift)}`
    : "Not enough history to backtest this segment — the overall accuracy is shown instead";

  return (
    <span className={cn("inline-flex items-center gap-1", className)} title={title}>
      <span className={cn("num", measured ? "text-text-secondary" : "text-text-muted")}>
        {formatPercent(value)}
      </span>
      {measured ? null : (
        <span
          aria-label="Estimated"
          className="border border-border px-1 text-tag font-medium uppercase tracking-[0.04em] text-text-muted"
        >
          est
        </span>
      )}
    </span>
  );
}

export function describeShift(shift: number | null | undefined): string {
  if (shift == null || Math.abs(shift) < 0.5) return "";
  return `, which moved its forecast ${formatSignedPercent(shift)}`;
}
