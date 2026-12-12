"use client";

import {
  Activity,
  ArrowDownRight,
  ArrowUpRight,
  ChevronDown,
  Gauge,
  Plus,
  Target,
  TrendingDown,
  TrendingUp,
  Wallet,
  type LucideIcon,
} from "lucide-react";
import { useId, useState } from "react";

import { Button, Card, EmptyState, ErrorState, Skeleton } from "@/components/ui/primitives";
import { useSummary } from "@/hooks/use-dashboard";
import { cn } from "@/lib/utils";
import { useUiStore } from "@/stores/ui-store";
import type { KpiCard as KpiCardModel } from "@/types/api";

const KPI_ICONS: Record<string, LucideIcon> = {
  total_forecast: Wallet,
  actual_ytd: Activity,
  forecast_accuracy: Target,
  weighted_mape: Gauge,
  best_case: TrendingUp,
  worst_case: TrendingDown,
};

const TONE_TEXT = {
  positive: "text-positive",
  negative: "text-negative",
  neutral: "text-text-muted",
} as const;

const TONE_BG = {
  positive: "bg-positive-soft",
  negative: "bg-negative-soft",
  neutral: "bg-surface-muted",
} as const;

export function KpiCards() {
  const { data, isLoading, isError, error, refetch } = useSummary();
  const openModal = useUiStore((state) => state.openModal);
  const [expanded, setExpanded] = useState(false);
  const gridId = useId();

  if (isLoading) {
    return (
      <div className="grid-kpi stagger">
        {Array.from({ length: 6 }).map((_, index) => (
          <Card key={index} className="p-3">
            <Skeleton className="h-6 w-6 " />
            <Skeleton className="mt-2.5 h-3 w-20" />
            <Skeleton className="mt-2 h-6 w-24" />
            <Skeleton className="mt-2 h-3 w-16" />
          </Card>
        ))}
      </div>
    );
  }

  if (isError) {
    return (
      <Card>
        <ErrorState error={error} onRetry={() => void refetch()} />
      </Card>
    );
  }

  if (!data?.has_data || data.kpis.length === 0) {
    return (
      <Card>
        <EmptyState
          icon={Wallet}
          title="No forecast yet"
          message="Upload a dataset and run a forecast to populate these metrics."
          action={
            <Button variant="primary" icon={Plus} onClick={() => openModal("configure-forecast")}>
              New forecast
            </Button>
          }
        />
      </Card>
    );
  }

  return (
    <>
      <div id={gridId} className="grid-kpi stagger">
        {data.kpis.map((kpi, index) => (
          <KpiTile key={kpi.key} kpi={kpi} className={index >= 2 && !expanded ? "hidden sm:flex" : undefined} />
        ))}
      </div>
      {data.kpis.length > 2 ? (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          aria-expanded={expanded}
          aria-controls={gridId}
          onClick={() => setExpanded(!expanded)}
          className="mt-1 sm:hidden"
        >
          {expanded ? "Fewer metrics" : "More metrics"}
          <ChevronDown className={cn("size-3.5 motion-safe:transition-transform", expanded && "rotate-180")} aria-hidden />
        </Button>
      ) : null}
    </>
  );
}

function KpiTile({ kpi, className }: { kpi: KpiCardModel; className?: string }) {
  const Icon = KPI_ICONS[kpi.key] ?? Activity;
  const Arrow = kpi.direction === "up" ? ArrowUpRight : ArrowDownRight;

  return (
    <Card className={cn("kpi-tile group flex min-w-0 flex-col p-3 sm:p-4", kpi.key === "total_forecast" && "kpi-tile--primary", className)}>
      <div className="flex min-h-9 items-start justify-between gap-2">
        <p className="min-w-0 text-caption font-medium leading-relaxed text-text-secondary">{kpi.label}</p>
        <span
          className={cn(
            "flex h-7 w-7 shrink-0 items-center justify-center rounded-input motion-safe:transition-transform motion-safe:group-hover:scale-110",
            TONE_BG[kpi.tone],
          )}
          aria-hidden
        >
          <Icon className={cn("h-3.5 w-3.5", TONE_TEXT[kpi.tone])} />
        </span>
      </div>

      <p key={kpi.display_value} className="kpi-value mt-4 text-kpi font-semibold tracking-[-0.04em] text-text-primary num">
        {kpi.display_value}
      </p>

      <div className="mt-3 space-y-1">
        {kpi.delta_display && kpi.direction !== "flat" ? (
          <span
            className={cn(
              "inline-flex items-center gap-0.5 rounded-chip border px-1 py-px text-caption font-medium",
              kpi.tone === "positive"
                ? "border-positive-border bg-positive-soft text-positive"
                : kpi.tone === "negative"
                  ? "border-negative-border bg-negative-soft text-negative"
                  : "border-border bg-surface-muted text-text-secondary",
            )}
          >
            <Arrow className="h-2.5 w-2.5" aria-hidden />
            {kpi.delta_display}
          </span>
        ) : null}
        {kpi.comparison_label ? (
          <span
            className="block truncate text-caption text-text-muted"
            title={kpi.comparison_label}
          >
            {kpi.comparison_label}
          </span>
        ) : null}
        {kpi.scope ? (
          <span className="block truncate text-caption text-warning" title={kpi.scope}>
            {kpi.scope}
          </span>
        ) : null}
      </div>
    </Card>
  );
}
