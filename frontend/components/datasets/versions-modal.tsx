"use client";

import { History, Target } from "lucide-react";

import { Modal } from "@/components/ui/modal";
import { Badge, EmptyState, ErrorState, Skeleton } from "@/components/ui/primitives";
import { useActualsFeeds, useDatasetVersions } from "@/hooks/use-dashboard";
import { formatDateRange, formatRelativeTime, shortDigest } from "@/lib/format";
import { labelGranularity } from "@/lib/periods";
import type { ActualsFeed, Dataset, DatasetVersion } from "@/types/api";

export function VersionsModal({
  dataset,
  onClose,
}: {
  dataset: Dataset | null;
  onClose: () => void;
}) {
  const versions = useDatasetVersions(dataset?.id);
  const feeds = useActualsFeeds(dataset?.id);

  return (
    <Modal
      open={dataset !== null}
      onClose={onClose}
      title={dataset ? `Versions of ${dataset.name}` : "Versions"}
      description="A version is the stored file, named by its SHA-256, with the mapping and settings in force. Changing either adds a version and never rewrites one, and every forecast keeps the version it trained on."
      size="lg"
    >
      <section aria-label="Versions">
        <h3 className="text-caption font-semibold uppercase tracking-[0.04em] text-text-muted">
          Versions
        </h3>
        {versions.isPending ? (
          <Rows />
        ) : versions.isError ? (
          <ErrorState error={versions.error} onRetry={() => void versions.refetch()} />
        ) : versions.data.length === 0 ? (
          <EmptyState
            icon={History}
            title="No version recorded yet"
            message="This dataset has no stored file to name, so nothing has been versioned."
          />
        ) : (
          <ol className="mt-2 divide-y divide-border">
            {versions.data.map((version, index) => (
              <VersionRow key={version.id} version={version} current={index === 0} />
            ))}
          </ol>
        )}
      </section>

      <section aria-label="Actuals feeds" className="mt-5">
        <h3 className="text-caption font-semibold uppercase tracking-[0.04em] text-text-muted">
          Actuals feeds
        </h3>
        {feeds.isPending ? (
          <Rows />
        ) : feeds.isError ? (
          <ErrorState error={feeds.error} onRetry={() => void feeds.refetch()} />
        ) : feeds.data.length === 0 ? (
          <EmptyState
            icon={Target}
            title="No actuals recorded yet"
            message="A feed starts the first time a forecast from this dataset is checked against real results."
          />
        ) : (
          <ul className="mt-2 divide-y divide-border">
            {feeds.data.map((feed) => (
              <FeedRow key={feed.id} feed={feed} />
            ))}
          </ul>
        )}
      </section>
    </Modal>
  );
}

function VersionRow({ version, current }: { version: DatasetVersion; current: boolean }) {
  const { config } = version;
  const settings = [
    config.target_column ? `Target ${config.target_column}` : "No target chosen",
    config.frequency,
    config.horizon ? `${config.horizon} ahead` : null,
  ].filter(Boolean);

  return (
    <li className="flex flex-wrap items-start justify-between gap-x-4 gap-y-1 py-2.5">
      <div className="min-w-0 space-y-0.5">
        <p className="flex items-center gap-2 text-body font-medium text-text-primary">
          <span className="num">v{version.number}</span>
          {current ? <Badge tone="accent">Current</Badge> : null}
          <span className="text-caption font-normal text-text-secondary">
            {settings.join(" · ")}
          </span>
        </p>
        <p className="text-caption text-text-muted num">
          {version.row_count.toLocaleString()} rows ·{" "}
          {formatDateRange(
            version.date_range_start,
            version.date_range_end,
            labelGranularity(config.frequency),
          )}
        </p>
        <p className="font-mono text-caption text-text-muted">
          data {shortDigest(version.content_sha256)} · mapping{" "}
          {shortDigest(version.config_sha256)}
        </p>
      </div>
      <span className="text-caption text-text-muted">{formatRelativeTime(version.created_at)}</span>
    </li>
  );
}

function FeedRow({ feed }: { feed: ActualsFeed }) {
  const periods = `${feed.periods} period${feed.periods === 1 ? "" : "s"}`;
  const sources = `${feed.sources} source dataset${feed.sources === 1 ? "" : "s"}`;

  return (
    <li className="space-y-0.5 py-2.5">
      <p className="text-body font-medium text-text-primary">{feed.name}</p>
      <p className="text-caption text-text-muted num">
        {periods} ·{" "}
        {formatDateRange(feed.first_period, feed.last_period, labelGranularity(feed.frequency))}
        {feed.series > 1 ? ` · ${feed.series - 1} series and the total` : null}
      </p>
      <p className="text-caption text-text-muted">
        {feed.revised > 0
          ? `${feed.revised} figure${feed.revised === 1 ? " was" : "s were"} restated, and the earlier reading is kept`
          : "Nothing restated"}{" "}
        · from {sources} · last recorded {formatRelativeTime(feed.last_revised_at)}
      </p>
    </li>
  );
}

function Rows() {
  return (
    <div className="mt-2 space-y-2">
      {Array.from({ length: 3 }).map((_, index) => (
        <Skeleton key={index} className="h-10 w-full" />
      ))}
    </div>
  );
}
