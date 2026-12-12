"use client";

import { usePrefetchQuery } from "@tanstack/react-query";
import dynamic from "next/dynamic";

import {
  AccessRefused,
  AwaitingApproval,
  NotConfiguredBanner,
  SignInPrompt,
} from "@/components/auth/sign-in-gate";
import { useAccessStream } from "@/hooks/use-access-stream";
import { ApiError } from "@/lib/api";
import { forecastPointsOptions, useCurrentUser, useSummary } from "@/hooks/use-dashboard";
import { useAuth } from "@/stores/auth-store";
import type { ComponentType } from "react";

import { AccountWorkspace } from "@/components/account/account-workspace";
import { AppSidebar, type AppSection } from "@/components/dashboard/app-sidebar";
import { CommandPalette } from "@/components/dashboard/command-palette";
import { ForecastActivity } from "@/components/dashboard/forecast-activity";
import { ForecastRunProvider } from "@/components/dashboard/forecast-run-watcher";
import { TopHeader } from "@/components/dashboard/top-header";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { ConnectionBanner } from "@/components/ui/connection-banner";
import { ErrorBoundary } from "@/components/ui/error-boundary";
import { ModalHeaderAside } from "@/components/ui/modal";
import { Skeleton } from "@/components/ui/primitives";
import { Toaster } from "@/components/ui/toaster";
import { useDashboardFilters, useUiStore } from "@/stores/ui-store";

function WorkspaceFallback() {
  return (
    <main className="min-w-0 flex-1 bg-canvas px-4 py-4 sm:px-6 sm:py-5" aria-busy="true">
      <div className="flex items-start justify-between gap-4">
        <div className="space-y-2"><Skeleton className="h-6 w-36" /><Skeleton className="h-3 w-64 max-w-[60vw]" /></div>
        <Skeleton className="h-8 w-24" />
      </div>
      <div className="mt-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
        {Array.from({ length: 4 }).map((_, index) => <Skeleton key={index} className="h-24" />)}
      </div>
      <div className="mt-3 grid gap-3 lg:grid-cols-2"><Skeleton className="h-72" /><Skeleton className="h-72" /></div>
    </main>
  );
}

function ForecastPrefetch({ runId }: { runId: string }) {
  const filters = useDashboardFilters();
  usePrefetchQuery(forecastPointsOptions(runId, filters));
  return null;
}

function DashboardFallback() {
  const { data } = useSummary();
  return (
    <>
      {data?.has_data && data.run_id ? <ForecastPrefetch runId={data.run_id} /> : null}
      <WorkspaceFallback />
    </>
  );
}

const Workspace = dynamic(
  () => import("@/components/dashboard/workspace").then((module) => module.Workspace),
  { loading: DashboardFallback },
);
const SeriesWorkspace = dynamic(
  () => import("@/components/series/series-workspace").then((module) => module.SeriesWorkspace),
  { loading: WorkspaceFallback },
);
const DatasetsWorkspace = dynamic(
  () => import("@/components/datasets/datasets-workspace").then((module) => module.DatasetsWorkspace),
  { loading: WorkspaceFallback },
);
const ReportsWorkspace = dynamic(
  () => import("@/components/reports/reports-workspace").then((module) => module.ReportsWorkspace),
  { loading: WorkspaceFallback },
);
const ScenariosWorkspace = dynamic(
  () => import("@/components/scenarios/scenarios-workspace").then((module) => module.ScenariosWorkspace),
  { loading: WorkspaceFallback },
);
const ConnectorsWorkspace = dynamic(
  () => import("@/components/connectors/connectors-workspace").then((module) => module.ConnectorsWorkspace),
  { loading: WorkspaceFallback },
);
const UsageWorkspace = dynamic(
  () => import("@/components/usage/usage-workspace").then((module) => module.UsageWorkspace),
  { loading: WorkspaceFallback },
);
const SettingsWorkspace = dynamic(
  () => import("@/components/settings/settings-workspace").then((module) => module.SettingsWorkspace),
  { loading: WorkspaceFallback },
);

const InsightsRail = dynamic(
  () => import("@/components/insights/insights-rail").then((module) => module.InsightsRail),
  {
    ssr: false,
    loading: () => (
      <div aria-hidden className="hidden w-insights shrink-0 border-l border-border bg-surface min-[1440px]:block" />
    ),
  },
);
const RailDrawer = dynamic(
  () => import("@/components/dashboard/rail-drawer").then((module) => module.RailDrawer),
);
const AddConnectorModal = dynamic(
  () => import("@/components/connectors/add-connector-modal").then((module) => module.AddConnectorModal),
);
const ConnectorImportModal = dynamic(
  () => import("@/components/connectors/connector-import-modal").then((module) => module.ConnectorImportModal),
);
const UploadDatasetModal = dynamic(
  () => import("@/components/dashboard/upload-dataset-modal").then((module) => module.UploadDatasetModal),
);
const ForecastModal = dynamic(
  () => import("@/components/dashboard/forecast-modal").then((module) => module.ForecastModal),
);
const ModelDetailModal = dynamic(
  () => import("@/components/dashboard/model-detail-modal").then((module) => module.ModelDetailModal),
);
const AllInsightsModal = dynamic(
  () => import("@/components/insights/all-insights-modal").then((module) => module.AllInsightsModal),
);
const SettingsModal = dynamic(
  () => import("@/components/dashboard/settings-modal").then((module) => module.SettingsModal),
);
const InsightDrawer = dynamic(
  () => import("@/components/insights/insight-drawer").then((module) => module.InsightDrawer),
);

const WORKSPACES: Record<AppSection, ComponentType> = {
  dashboard: Workspace,
  series: SeriesWorkspace,
  datasets: DatasetsWorkspace,
  reports: ReportsWorkspace,
  scenarios: ScenariosWorkspace,
  connectors: ConnectorsWorkspace,
  usage: UsageWorkspace,
  account: AccountWorkspace,
  settings: SettingsWorkspace,
};

function LazyOverlayHost() {
  const modal = useUiStore((state) => state.modal);
  const mobileRail = useUiStore((state) => state.mobileRail);
  const insight = useUiStore((state) => state.insightDrawer);
  const closeModal = useUiStore((state) => state.closeModal);
  const closeRail = useUiStore((state) => state.closeRail);
  const closeInsight = useUiStore((state) => state.closeInsight);

  const dismiss = () => {
    closeModal();
    closeRail();
    closeInsight();
  };

  return (
    <ErrorBoundary label="dialog" resetKey={`${modal}:${mobileRail}:${insight?.id}`} onDismiss={dismiss}>
      {mobileRail ? <RailDrawer /> : null}
      {modal === "add-connector" || modal === "edit-connector" ? <AddConnectorModal /> : null}
      {modal === "connector-import" ? <ConnectorImportModal /> : null}
      {modal === "upload-dataset" ? <UploadDatasetModal /> : null}
      {modal === "configure-forecast" ? <ForecastModal /> : null}
      {modal === "model-detail" ? <ModelDetailModal /> : null}
      {modal === "all-insights" ? <AllInsightsModal /> : null}
      {modal === "settings" ? <SettingsModal /> : null}
      {insight ? <InsightDrawer /> : null}
    </ErrorBoundary>
  );
}

export function DashboardShell({ section = "dashboard" }: { section?: AppSection }) {
  const SectionWorkspace = WORKSPACES[section];
  const { user, ready, configured } = useAuth();
  const { data: me, error: meError } = useCurrentUser();

  useAccessStream(Boolean(configured && ready && user));

  if (configured && ready && !user) {
    return (
      <div className="min-h-[100dvh] bg-canvas">
        <SignInPrompt />
      </div>
    );
  }

  if (me?.status === "pending") {
    return (
      <div className="min-h-[100dvh] bg-canvas">
        <AwaitingApproval email={me.email} />
      </div>
    );
  }

  if (me?.status === "rejected") {
    return (
      <div className="min-h-[100dvh] bg-canvas">
        <AccessRefused />
      </div>
    );
  }

  if (meError instanceof ApiError && meError.status === 403) {
    return (
      <div className="min-h-[100dvh] bg-canvas">
        <AccessRefused reason={meError.message} />
      </div>
    );
  }

  return (
    <ForecastRunProvider>
      <div className="flex h-[100dvh] flex-col overflow-hidden bg-canvas">
        <a
          href="#main-content"
          className="fixed left-3 top-3 z-[100] -translate-y-20 rounded-button bg-accent px-3 py-2 text-on-accent focus:translate-y-0"
        >
          Skip to main content
        </a>
        {configured ? null : <NotConfiguredBanner />}
        <ConnectionBanner />
        <TopHeader section={section} />
        <div className="flex min-h-0 flex-1">
          <AppSidebar />
          <ErrorBoundary label="workspace" variant="page" resetKey={section}>
            <SectionWorkspace />
          </ErrorBoundary>
          {section === "dashboard" ? (
            <ErrorBoundary label="insights panel">
              <InsightsRail />
            </ErrorBoundary>
          ) : null}
        </div>
        <CommandPalette />
        <Toaster />
        <ModalHeaderAside.Provider value={<ForecastActivity placement="dialog" />}>
          <LazyOverlayHost />
        </ModalHeaderAside.Provider>
        <ForecastActivity placement="corner" />
        <ConfirmDialog />
      </div>
    </ForecastRunProvider>
  );
}
