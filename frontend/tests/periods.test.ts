import { describe, expect, it } from "vitest";

import { formatDateRange, formatHour } from "@/lib/format";
import {
  addPeriods,
  labelGranularity,
  periodWindowEnd,
  periodWord,
  periodsPerYear,
  rangeFrequency,
} from "@/lib/periods";

describe("addPeriods", () => {
  it("steps in the unit the run was fitted at", () => {
    expect(addPeriods("2026-01-01", 3, "daily")).toBe("2026-01-04");
    expect(addPeriods("2026-01-01", 3, "weekly")).toBe("2026-01-22");
    expect(addPeriods("2026-01-01", 3, "monthly")).toBe("2026-04-01");
    expect(addPeriods("2026-01-01", 3, "quarterly")).toBe("2026-10-01");
    expect(addPeriods("2026-01-01", 3, "yearly")).toBe("2029-01-01");
  });

  it("steps hourly data an hour at a time and keeps the time", () => {
    expect(addPeriods("2026-01-01T22:00:00", 3, "hourly")).toBe("2026-01-02T01:00:00");
    expect(addPeriods("2026-01-01", 5, "hourly")).toBe("2026-01-01T05:00:00");
    expect(periodWindowEnd("2026-01-01T00:00:00", 24, "hourly")).toBe("2026-01-01T23:00:00");
  });

  it("crosses year boundaries", () => {
    expect(addPeriods("2025-11-01", 3, "monthly")).toBe("2026-02-01");
  });

  it("ignores a time component and survives an unparseable date", () => {
    expect(addPeriods("2026-01-01T12:00:00", 1, "monthly")).toBe("2026-02-01");
    expect(addPeriods("not-a-date", 1, "monthly")).toBe("not-a-date");
  });
});

describe("periodWindowEnd", () => {
  it("counts the starting period, so six months ends in the sixth", () => {
    expect(periodWindowEnd("2026-01-01", 6, "monthly")).toBe("2026-06-01");
    expect(periodWindowEnd("2026-01-01", 1, "monthly")).toBe("2026-01-01");
  });

  it("never runs backwards from a zero or negative count", () => {
    expect(periodWindowEnd("2026-01-01", 0, "monthly")).toBe("2026-01-01");
  });
});

describe("periodWord", () => {
  it("names the step in the reader's own unit", () => {
    expect(periodWord("daily", 6)).toBe("days");
    expect(periodWord("weekly", 6)).toBe("weeks");
    expect(periodWord("monthly", 6)).toBe("months");
    expect(periodWord("quarterly", 6)).toBe("quarters");
    expect(periodWord("yearly", 6)).toBe("years");
    expect(periodWord("hourly", 6)).toBe("hours");
    expect(periodWord("hourly", 1)).toBe("hour");
  });

  it("takes the singular for one, and falls back to months", () => {
    expect(periodWord("weekly", 1)).toBe("week");
    expect(periodWord(null, 3)).toBe("months");
    expect(periodWord(undefined, 1)).toBe("month");
  });
});

describe("labelGranularity", () => {
  it("asks for day precision only where months would collapse", () => {
    expect(labelGranularity("daily")).toBe("day");
    expect(labelGranularity("weekly")).toBe("day");
    expect(labelGranularity("monthly")).toBe("month");
    expect(labelGranularity("quarterly")).toBe("month");
    expect(labelGranularity("yearly")).toBe("month");
    expect(labelGranularity(null)).toBe("month");
    expect(labelGranularity("hourly")).toBe("hour");
  });

  it("labels hourly points with their time and picks dates in whole days", () => {
    expect(formatHour("2026-03-22T01:00:00")).toBe("Mar 22, 01:00");
    expect(formatHour("2026-03-22")).toBe("Mar 22");
    expect(formatDateRange("2026-03-22T00:00:00", "2026-03-22T23:00:00", "hour")).toBe(
      "Mar 22, 00:00 – Mar 22, 23:00",
    );
    expect(rangeFrequency("hourly")).toBe("daily");
    expect(rangeFrequency("weekly")).toBe("weekly");
    expect(periodsPerYear("hourly")).toBe(8766);
  });

  it("drives the range label", () => {
    expect(formatDateRange("2026-01-05", "2026-01-19", "day")).toBe("Jan 5 – Jan 19");
    expect(formatDateRange("2026-01-05", "2026-06-19")).toBe("Jan 2026 – Jun 2026");
  });
});
