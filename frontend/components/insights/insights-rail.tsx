"use client";

import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import {
  AlertTriangle,
  ArrowUpRight,
  Flame,
  Lightbulb,
  MoreHorizontal,
  ShieldAlert,
  Sparkles,
  TrendingDown,
  TrendingUp,
  Waves,
  type LucideIcon,
  PanelRightClose,
  PanelRightOpen,
} from "lucide-react";
import { useEffect, useState } from "react";

import {
  Button,
  EmptyState,
  ErrorState,
  MENU_CONTENT,
  MENU_ITEM,
  Skeleton,
} from "@/components/ui/primitives";
import { ProviderLogo } from "@/components/ui/provider-logo";
import { usePlainInsights, useInsights, useRewriteInsights } from "@/hooks/use-dashboard";
import { formatMetric } from "@/lib/format";
import { PROVIDERS, loadLlmConfig } from "@/lib/llm-config";
import { cn } from "@/lib/utils";
import { usePrefsStore } from "@/stores/prefs-store";
import { useUiStore } from "@/stores/ui-store";
import type { Insight, InsightSeverity, InsightType } from "@/types/api";

const TYPE_ICONS: Record<InsightType, LucideIcon> = {
  accuracy_change: TrendingUp,
  forecast_gap: Flame,
  regional_growth: ArrowUpRight,
  category_decline: TrendingDown,
  anomaly: AlertTriangle,
  confidence_widening: Waves,
  worst_case_risk: ShieldAlert,
  driver_positive: TrendingUp,
  driver_negative: TrendingDown,
  recommendation: Lightbulb,
};

const TYPE_LABELS: Record<InsightType, string> = {
  accuracy_change: "Accuracy",
  forecast_gap: "Plan gap",
  regional_growth: "Region",
  category_decline: "Category",
  anomaly: "Anomaly",
  confidence_widening: "Uncertainty",
  worst_case_risk: "Downside risk",
  driver_positive: "Positive driver",
  driver_negative: "Negative driver",
  recommendation: "Recommendation",
};

const SEVERITY_LABELS: Record<InsightSeverity, string> = {
  positive: "Opportunity",
  info: "Monitor",
  warning: "Review",
  critical: "Act now",
};

const SEVERITY_STYLES: Record<
  InsightSeverity,
  { border: string; iconBg: string; iconText: string; title: string }
> = {
  positive: {
    border: "border-positive-border",
    iconBg: "bg-positive-soft",
    iconText: "text-positive",
    title: "text-positive",
  },
  info: {
    border: "border-border",
    iconBg: "bg-surface-muted",
    iconText: "text-text-secondary",
    title: "text-text-primary",
  },
  warning: {
    border: "border-warning-border",
    iconBg: "bg-warning-soft",
    iconText: "text-warning",
    title: "text-warning",
  },
  critical: {
    border: "border-negative-border",
    iconBg: "bg-negative-soft",
    iconText: "text-negative",
    title: "text-negative",
  },
};

const INSIGHTS_WIDTH = { expanded: "w-insights", collapsed: "w-[46px]" } as const;

export function InsightsRail() {
  const collapsed = usePrefsStore((state) => state.insightsCollapsed);
  const toggle = usePrefsStore((state) => state.toggleInsights);
  const { data } = useInsights();
  const count = data?.items.length ?? 0;

  return (
    <aside
      id="app-insights"
      aria-label="Forecast insights"
      data-collapsed={collapsed ? "" : undefined}
      className={cn(
        "hidden shrink-0 flex-col overflow-hidden border-l border-border bg-surface min-[1440px]:flex",
        "transition-[width] duration-200 ease-out motion-reduce:transition-none",
        collapsed ? INSIGHTS_WIDTH.collapsed : INSIGHTS_WIDTH.expanded,
      )}
    >
      {collapsed ? (
        <button
          type="button"
          onClick={toggle}
          aria-label="Expand forecast insights"
          aria-expanded={false}
          aria-controls="app-insights"
          className="flex w-[46px] flex-1 flex-col items-center gap-2 py-4 text-text-muted transition-colors duration-fast hover:bg-surface-muted hover:text-text-primary"
        >
          <PanelRightOpen className="h-4 w-4" aria-hidden />
          <Sparkles className="h-3.5 w-3.5 text-accent" aria-hidden />
          {count > 0 ? <span className="text-caption num">{count}</span> : null}
        </button>
      ) : (
        <InsightsRailBody onCollapse={toggle} />
      )}
    </aside>
  );
}

function useConfiguredProvider(): { id: string; label: string } | null {
  const [provider, setProvider] = useState<{ id: string; label: string } | null>(null);

  useEffect(() => {
    const config = loadLlmConfig();
    if (!config.apiKey.trim()) return;
    const known = PROVIDERS.find((entry) => entry.value === config.provider);
    setProvider({ id: config.provider, label: known?.label ?? config.provider });
  }, []);

  return provider;
}

export function InsightsRailBody({ onCollapse }: { onCollapse?: () => void } = {}) {
  const { data, isLoading, isError, error, refetch } = useInsights();
  const openInsight = useUiStore((state) => state.openInsight);
  const openModal = useUiStore((state) => state.openModal);
  const provider = useConfiguredProvider();
  const rewrite = useRewriteInsights();
  const plain = usePlainInsights();

  const items = data?.items ?? [];
  const rewritten = items.filter((insight) => insight.llm_rewritten).length;
  const busy = rewrite.isPending || plain.isPending;

  return (
    <>
      <div className={cn("px-4 pb-2 pt-4", !onCollapse && "pr-14 fine:pr-12")}>
        <div className="flex items-center gap-1.5">
          <Sparkles className="h-3.5 w-3.5 text-accent" aria-hidden />
          <h2 className="text-subhead font-semibold text-text-primary">Decision Brief</h2>
          {items.length > 0 ? (
            <span className="ml-auto text-caption text-text-muted num">{items.length}</span>
          ) : null}
          {onCollapse ? (
            <button
              type="button"
              onClick={onCollapse}
              aria-label="Collapse forecast insights"
              aria-expanded
              aria-controls="app-insights"
              className={cn(
                items.length > 0 ? "" : "ml-auto",
                "flex h-7 w-7 items-center justify-center text-text-muted",
                "transition-colors duration-fast hover:bg-surface-muted hover:text-text-primary",
              )}
            >
              <PanelRightClose className="h-4 w-4" aria-hidden />
            </button>
          ) : null}

          <DropdownMenu.Root>
            <DropdownMenu.Trigger asChild>
              <button
                type="button"
                aria-label="Insight wording"
                disabled={items.length === 0}
                className={cn(
                  "inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-button",
                  "text-text-muted transition-colors duration-fast",
                  "hover:bg-surface-muted hover:text-text-primary",
                  "disabled:pointer-events-none disabled:opacity-40",
                  items.length === 0 ? "" : "ml-0.5",
                )}
              >
                <MoreHorizontal className="h-4 w-4" aria-hidden />
              </button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Portal>
              <DropdownMenu.Content align="end" sideOffset={4} className={MENU_CONTENT}>
                <DropdownMenu.Item
                  disabled={!provider || busy}
                  onSelect={() => rewrite.mutate()}
                  className={MENU_ITEM}
                >
                  {provider ? (
                    <ProviderLogo provider={provider.id} className="h-3.5 w-3.5" />
                  ) : null}
                  {provider ? `Reword with ${provider.label}` : "Reword with AI"}
                </DropdownMenu.Item>
                <DropdownMenu.Item
                  disabled={rewritten === 0 || busy}
                  onSelect={() => plain.mutate()}
                  className={MENU_ITEM}
                >
                  Use the plain wording
                </DropdownMenu.Item>
                <DropdownMenu.Separator className="my-1 h-px bg-border" />
                <DropdownMenu.Item onSelect={() => openModal("settings")} className={MENU_ITEM}>
                  Choose a provider…
                </DropdownMenu.Item>
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu.Root>
        </div>

        {items.length > 0 ? (
          <p className="mt-1 flex items-center gap-1.5 text-caption text-text-muted">
            {rewritten > 0 && provider ? (
              <>
                <ProviderLogo provider={provider.id} className="h-3 w-3" />
                <span>{provider.label} refined the wording. Forecast Hub computed every figure.</span>
              </>
            ) : (
              <span>
                Ranked by urgency from computed forecast signals.
                {provider ? "" : " Add a provider only if you want the wording refined."}
              </span>
            )}
          </p>
        ) : null}

        <div className="mt-2.5 h-px w-full bg-gradient-to-r from-accent-border to-transparent" />
      </div>

      <div className="scroll-thin stagger min-h-0 flex-1 space-y-2.5 overflow-y-auto px-3 pb-3">
        {isLoading ? (
          Array.from({ length: 5 }).map((_, index) => (
            <div key={index} className="rounded-card border border-border p-3" aria-hidden>
              <Skeleton className="h-3.5 w-32" />
              <Skeleton className="mt-2 h-3 w-full" />
              <Skeleton className="mt-1.5 h-3 w-4/5" />
              <Skeleton className="mt-2.5 h-3 w-20" />
            </div>
          ))
        ) : isError ? (
          <ErrorState error={error} onRetry={() => void refetch()} />
        ) : items.length === 0 ? (
          <EmptyState
            className="rounded-card border border-dashed border-border"
            icon={Sparkles}
            title="No insights yet"
            message="Insights are derived from a completed forecast run."
          />
        ) : (
          items.map((insight) => (
            <InsightCard key={insight.id} insight={insight} onOpen={() => openInsight(insight)} />
          ))
        )}
      </div>

      <div className="border-t border-border p-3">
        <Button
          variant="secondary"
          size="md"
          className="w-full"
          disabled={items.length === 0}
          onClick={() => openModal("all-insights")}
        >
          Open Decision Brief
        </Button>
      </div>
    </>
  );
}

export function InsightCard({ insight, onOpen }: { insight: Insight; onOpen: () => void }) {
  const Icon = TYPE_ICONS[insight.type] ?? Sparkles;
  const style = SEVERITY_STYLES[insight.severity];

  return (
    <article className={cn("rounded-card border bg-surface p-3.5", style.border)}>
      <div className="mb-2 flex items-center justify-between gap-2">
        <span className={cn("font-mono text-micro font-medium uppercase tracking-[0.11em]", style.title)}>
          {SEVERITY_LABELS[insight.severity]} · {TYPE_LABELS[insight.type]}
        </span>
        <span className="shrink-0 text-caption font-semibold text-text-primary num">
          {formatMetric(insight.metric_value, insight.metric_unit)}
        </span>
      </div>

      <div className="flex items-start gap-2.5">
        <span
          className={cn(
            "mt-px flex h-6 w-6 shrink-0 items-center justify-center",
            style.iconBg,
          )}
          aria-hidden
        >
          <Icon className={cn("h-3.5 w-3.5", style.iconText)} />
        </span>
        <h3 className="text-body font-semibold text-text-primary">
          {insight.title}
        </h3>
      </div>

      <p className="mt-2 line-clamp-3 text-caption text-text-secondary">
        {insight.explanation}
      </p>

      <div className="mt-3 border-l-2 border-accent-border bg-accent-soft/50 px-2.5 py-2">
        <p className="font-mono text-micro font-medium uppercase tracking-[0.1em] text-accent">Next move</p>
        <p className="mt-1 line-clamp-2 text-caption text-text-primary">{insight.suggested_action}</p>
      </div>

      <div className="mt-2.5 flex items-center justify-between gap-2">
        <span className="text-micro text-text-muted">
          {insight.llm_rewritten ? "AI-refined wording · computed facts" : "Computed by Forecast Hub"}
        </span>
        <button
          type="button"
          onClick={onOpen}
          className="shrink-0 text-caption font-medium text-accent transition-colors duration-fast hover:text-accent-hover"
        >
          View analysis →
        </button>
      </div>
    </article>
  );
}
