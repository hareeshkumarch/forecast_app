import type { ForecastView, ModelKind } from "@/types/api";

export const FORECAST_VIEW_LABELS: Record<ForecastView, string> = {
  base: "Base Case",
  best: "Best Case",
  worst: "Worst Case",
};

let currencySymbol = "$";

export function setCurrencySymbol(symbol: string): void {
  currencySymbol = symbol || "$";
}

const SCALES: [number, string, number][] = [
  [1e12, "T", 2],
  [1e9, "B", 2],
  [1e6, "M", 2],
  [1e3, "K", 1],
];

const EXPONENT_BELOW = 1e-4;

const SIGNIFICANT = 3;
const WHOLE_NUMBER = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
const MONTH_YEAR = new Intl.DateTimeFormat("en-US", { month: "short", year: "numeric", timeZone: "UTC" });
const MONTH_DAY = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
const MONTH_DAY_HOUR = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
  timeZone: "UTC",
});
const MONTH_DAY_YEAR = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  year: "numeric",
  timeZone: "UTC",
});
const MONTH_DAY_YEAR_HOUR = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
  timeZone: "UTC",
});

export function formatCompact(value: number | null | undefined, currency = true): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";

  const prefix = currency ? currencySymbol : "";
  const sign = value < 0 ? "-" : "";
  const magnitude = Math.abs(value);

  for (const [threshold, suffix, digits] of SCALES) {
    if (magnitude >= threshold) {
      return `${sign}${prefix}${(magnitude / threshold).toFixed(digits)}${suffix}`;
    }
  }

  if (magnitude >= 1) {
    return `${sign}${prefix}${WHOLE_NUMBER.format(magnitude)}`;
  }
  if (magnitude === 0) return `${prefix}0`;
  if (magnitude < EXPONENT_BELOW) {
    return `${sign}${prefix}${magnitude.toExponential(SIGNIFICANT - 1)}`;
  }

  const places = SIGNIFICANT - 1 - Math.floor(Math.log10(magnitude));
  const trimmed = magnitude.toFixed(places).replace(/\.?0+$/, "");
  return `${sign}${prefix}${trimmed}`;
}

export function formatPercent(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return `${value.toFixed(digits)}%`;
}

export function formatSignedPercent(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return `${value >= 0 ? "+" : ""}${value.toFixed(digits)}%`;
}

export function formatInteger(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return WHOLE_NUMBER.format(value);
}

export function formatMonth(iso: string): string {
  const date = new Date(`${iso.slice(0, 10)}T00:00:00Z`);
  return Number.isNaN(date.getTime()) ? "Invalid Date" : MONTH_YEAR.format(date);
}

export function formatDayMonth(iso: string): string {
  const date = new Date(`${iso.slice(0, 10)}T00:00:00Z`);
  return Number.isNaN(date.getTime()) ? "Invalid Date" : MONTH_DAY.format(date);
}

export function formatHour(iso: string): string {
  if (iso.length <= 10) return formatDayMonth(iso);
  const date = new Date(`${iso.slice(0, 19)}Z`);
  return Number.isNaN(date.getTime()) ? "Invalid Date" : MONTH_DAY_HOUR.format(date);
}

export function periodFormatter(granularity: "hour" | "day" | "month"): (iso: string) => string {
  if (granularity === "hour") return formatHour;
  return granularity === "day" ? formatDayMonth : formatMonth;
}

function yearOf(iso: string): number | null {
  return /^\d{4}/.test(iso) ? Number(iso.slice(0, 4)) : null;
}

function formatWithYear(iso: string, granularity: "hour" | "day" | "month"): string {
  if (granularity === "month") return formatMonth(iso);
  const timed = granularity === "hour" && iso.length > 10;
  const date = new Date(timed ? `${iso.slice(0, 19)}Z` : `${iso.slice(0, 10)}T00:00:00Z`);
  if (Number.isNaN(date.getTime())) return "Invalid Date";
  return (timed ? MONTH_DAY_YEAR_HOUR : MONTH_DAY_YEAR).format(date);
}

export function formatDated(
  iso: string,
  granularity: "hour" | "day" | "month" = "month",
  now: Date = new Date(),
): string {
  return yearOf(iso) === now.getFullYear()
    ? periodFormatter(granularity)(iso)
    : formatWithYear(iso, granularity);
}

export function formatDateRange(
  start: string | null,
  end: string | null,
  granularity: "hour" | "day" | "month" = "month",
  now: Date = new Date(),
): string {
  if (!start || !end) return "All dates";
  const format = periodFormatter(granularity);
  const range = `${format(start)} – ${format(end)}`;
  const startYear = yearOf(start);
  const endYear = yearOf(end);
  if (granularity === "month" || startYear === null || endYear === null) return range;
  if (startYear !== endYear) {
    return `${formatWithYear(start, granularity)} – ${formatWithYear(end, granularity)}`;
  }
  return startYear === now.getFullYear() ? range : `${range}, ${startYear}`;
}

export function formatRelativeTime(iso: string | null): string {
  if (!iso) return "—";

  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "—";

  const seconds = Math.round((Date.now() - then) / 1000);
  if (seconds < 60) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86_400) return `${Math.floor(seconds / 3600)}h ago`;
  return `${Math.floor(seconds / 86_400)}d ago`;
}

export function formatTimeUntil(iso: string | null): string {
  if (!iso) return "—";

  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "—";

  const seconds = Math.round((then - Date.now()) / 1000);
  if (seconds < 60) return "due now";
  if (seconds < 3600) return `in ${Math.ceil(seconds / 60)}m`;
  if (seconds < 86_400) return `in ${Math.round(seconds / 3600)}h`;
  return `in ${Math.round(seconds / 86_400)}d`;
}

export function shortDigest(sha256: string): string {
  return sha256.slice(0, 12);
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function articleFor(value: number): "a" | "an" {
  const digits = String(Math.trunc(Math.abs(value)));
  const spokenWithVowel =
    digits.startsWith("8") || (/^1[18]/.test(digits) && digits.length % 3 === 2);
  return spokenWithVowel ? "an" : "a";
}

export function humanizeKey(key: string): string {
  const spaced = key.replace(/_/g, " ");
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

const MODEL_NAMES: Record<ModelKind, string> = {
  naive: "Naive",
  seasonal_naive: "Seasonal Naive",
  holt_winters: "Holt-Winters",
  ets: "Auto-ETS",
  theta: "Theta",
  croston: "Croston",
  sarimax: "SARIMAX",
  prophet: "Prophet",
  gradient_boosting: "Gradient Boosting",
  ensemble: "Ensemble",
};

const MODEL_NAME_BY_KIND = new Map<string, string>(Object.entries(MODEL_NAMES));

export function humanizeModel(model: string | null | undefined): string {
  if (!model) return "—";
  const known = MODEL_NAME_BY_KIND.get(model);
  if (known) return known;
  return model
    .split("_")
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");
}

export function formatMetric(value: number, unit: string, currency = true): string {
  switch (unit) {
    case "percent":
      return formatPercent(value);
    case "percentage_points":
      return `${value >= 0 ? "+" : ""}${value.toFixed(1)}pp`;
    case "count":
      return formatInteger(value);
    case "ratio":
      return `${value.toFixed(2)}x`;
    case "std_dev":
      return `${value.toFixed(1)}σ`;
    default:
      return formatCompact(value, currency);
  }
}
