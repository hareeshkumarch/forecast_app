import type { ForecastFrequency } from "@/types/api";

export type Granularity = "hour" | "day" | "month";

function addHours(iso: string, hours: number): string {
  const text = iso.length > 10 ? iso.slice(0, 19) : `${iso.slice(0, 10)}T00:00:00`;
  const date = new Date(`${text}Z`);
  if (Number.isNaN(date.getTime())) return iso;
  date.setUTCHours(date.getUTCHours() + hours);
  return date.toISOString().slice(0, 19);
}

export function addPeriods(iso: string, periods: number, frequency: ForecastFrequency): string {
  if (frequency === "hourly") return addHours(iso, periods);
  const date = new Date(`${iso.slice(0, 10)}T00:00:00Z`);
  if (Number.isNaN(date.getTime())) return iso.slice(0, 10);

  switch (frequency) {
    case "daily":
      date.setUTCDate(date.getUTCDate() + periods);
      break;
    case "weekly":
      date.setUTCDate(date.getUTCDate() + periods * 7);
      break;
    case "quarterly":
      date.setUTCMonth(date.getUTCMonth() + periods * 3);
      break;
    case "yearly":
      date.setUTCFullYear(date.getUTCFullYear() + periods);
      break;
    case "monthly":
    default:
      date.setUTCMonth(date.getUTCMonth() + periods);
      break;
  }

  return date.toISOString().slice(0, 10);
}

export function periodWindowEnd(
  start: string,
  count: number,
  frequency: ForecastFrequency,
): string {
  return addPeriods(start, Math.max(count - 1, 0), frequency);
}

export function labelGranularity(frequency: ForecastFrequency | null | undefined): Granularity {
  if (frequency === "hourly") return "hour";
  return frequency === "daily" || frequency === "weekly" ? "day" : "month";
}

export function rangeFrequency(frequency: ForecastFrequency): ForecastFrequency {
  return frequency === "hourly" ? "daily" : frequency;
}

export function periodsPerYear(frequency: ForecastFrequency | null | undefined): number {
  switch (frequency) {
    case "hourly":
      return 8766;
    case "daily":
      return 365;
    case "weekly":
      return 52;
    case "quarterly":
      return 4;
    case "yearly":
      return 1;
    case "monthly":
    default:
      return 12;
  }
}

const PERIOD_WORDS: Record<ForecastFrequency, [string, string]> = {
  hourly: ["hour", "hours"],
  daily: ["day", "days"],
  weekly: ["week", "weeks"],
  monthly: ["month", "months"],
  quarterly: ["quarter", "quarters"],
  yearly: ["year", "years"],
};

export function periodWord(
  frequency: ForecastFrequency | null | undefined,
  count: number,
): string {
  const [singular, plural] = PERIOD_WORDS[frequency ?? "monthly"] ?? ["period", "periods"];
  return count === 1 ? singular : plural;
}

export function periodsAgo(
  periods: number,
  frequency: ForecastFrequency | null | undefined,
): string {
  return `${periods} ${periodWord(frequency, periods)} earlier`;
}
