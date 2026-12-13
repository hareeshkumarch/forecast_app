import { describe, expect, it } from "vitest";

import {
  articleFor,
  formatBytes,
  formatCompact,
  formatDated,
  formatDateRange,
  formatMetric,
  formatMonth,
  formatPercent,
  formatSignedPercent,
  formatTimeUntil,
  humanizeModel,
} from "@/lib/format";

const MID_2026 = new Date("2026-06-15T12:00:00Z");

describe("formatCompact", () => {
  it("matches the backend's compact notation", () => {
    expect(formatCompact(24_240_000)).toBe("$24.24M");
    expect(formatCompact(930_600)).toBe("$930.6K");
    expect(formatCompact(2_480_000_000)).toBe("$2.48B");
    expect(formatCompact(842)).toBe("$842");
  });

  it("handles negatives with the sign outside the symbol", () => {
    expect(formatCompact(-102_100)).toBe("-$102.1K");
  });

  it("can drop the currency symbol", () => {
    expect(formatCompact(18_240, false)).toBe("18.2K");
  });

  it("renders an em dash for missing or non-finite values", () => {
    expect(formatCompact(null)).toBe("—");
    expect(formatCompact(undefined)).toBe("—");
    expect(formatCompact(Number.NaN)).toBe("—");
    expect(formatCompact(Number.POSITIVE_INFINITY)).toBe("—");
  });

  it("carries on past billions", () => {
    expect(formatCompact(33_160_310_000_000)).toBe("$33.16T");
    expect(formatCompact(4.2e12)).toBe("$4.20T");
  });

  it("keeps the significant digits of a value below one", () => {
    expect(formatCompact(0.42)).toBe("$0.42");
    expect(formatCompact(0.0031)).toBe("$0.0031");
    expect(formatCompact(3.1e-6)).toBe("$3.10e-6");
    expect(formatCompact(0)).toBe("$0");
  });

  it("rounds a tie the way the backend does, so a card and its report agree", () => {
    expect(formatCompact(1250)).toBe("$1.3K");
    expect(formatCompact(1_250_000_000_000)).toBe("$1.25T");
  });

  it("never renders a real magnitude as a bare zero or a blank", () => {
    for (let exponent = -12; exponent <= 15; exponent += 1) {
      const rendered = formatCompact(1.7 * 10 ** exponent);
      expect(rendered, `1.7e${exponent}`).not.toBe("$0");
      expect(rendered, `1.7e${exponent}`).not.toBe("—");
    }
  });
});

describe("percentages", () => {
  it("formats plain and signed percentages", () => {
    expect(formatPercent(90.9)).toBe("90.9%");
    expect(formatSignedPercent(23.4)).toBe("+23.4%");
    expect(formatSignedPercent(-17.0)).toBe("-17.0%");
  });

  it("returns an em dash rather than 0% for missing data", () => {
    expect(formatPercent(null)).toBe("—");
    expect(formatSignedPercent(null)).toBe("—");
  });
});

describe("dates", () => {
  it("parses ISO dates as UTC so the label cannot shift a day", () => {
    expect(formatMonth("2026-01-01")).toBe("Jan 2026");
    expect(formatMonth("2025-12-01T00:00:00")).toBe("Dec 2025");
  });

  it("formats a range, falling back when either end is missing", () => {
    expect(formatDateRange("2026-01-01", "2026-06-01")).toBe("Jan 2026 – Jun 2026");
    expect(formatDateRange(null, "2026-06-01")).toBe("All dates");
  });

  it("leaves the year off a range of days inside the current year", () => {
    expect(formatDateRange("2026-01-05", "2026-01-19", "day", MID_2026)).toBe("Jan 5 – Jan 19");
  });

  it("says the year once when a range of days sits in another year", () => {
    expect(formatDateRange("2025-01-02", "2025-12-29", "day", MID_2026)).toBe(
      "Jan 2 – Dec 29, 2025",
    );
    expect(formatDateRange("2027-01-04", "2027-03-29", "day", MID_2026)).toBe(
      "Jan 4 – Mar 29, 2027",
    );
  });

  it("keeps the year on both ends when a range spans more than one", () => {
    expect(formatDateRange("2023-01-02", "2025-12-29", "day", MID_2026)).toBe(
      "Jan 2, 2023 – Dec 29, 2025",
    );
    expect(formatDateRange("2025-12-29", "2026-01-04", "day", MID_2026)).toBe(
      "Dec 29, 2025 – Jan 4, 2026",
    );
  });

  it("keeps the year on a range of hours the same way", () => {
    expect(formatDateRange("2026-03-22T00:00:00", "2026-03-22T23:00:00", "hour", MID_2026)).toBe(
      "Mar 22, 00:00 – Mar 22, 23:00",
    );
    expect(formatDateRange("2024-03-01T00:00:00", "2024-03-22T23:00:00", "hour", MID_2026)).toBe(
      "Mar 1, 00:00 – Mar 22, 23:00, 2024",
    );
    expect(formatDateRange("2024-12-31T22:00:00", "2025-01-01T03:00:00", "hour", MID_2026)).toBe(
      "Dec 31, 2024, 22:00 – Jan 1, 2025, 03:00",
    );
    expect(formatDateRange("2024-03-01", "2024-03-22", "hour", MID_2026)).toBe(
      "Mar 1 – Mar 22, 2024",
    );
  });

  it("always shows the year on a range of months", () => {
    expect(formatDateRange("2023-01-01", "2025-06-01", "month", MID_2026)).toBe(
      "Jan 2023 – Jun 2025",
    );
  });

  it("says the year of a single date unless it is this year", () => {
    expect(formatDated("2026-01-05", "day", MID_2026)).toBe("Jan 5");
    expect(formatDated("2023-01-05", "day", MID_2026)).toBe("Jan 5, 2023");
    expect(formatDated("2023-01-05T09:00:00", "hour", MID_2026)).toBe("Jan 5, 2023, 09:00");
    expect(formatDated("2026-06-01", "month", MID_2026)).toBe("Jun 2026");
  });

  it("says how long until a scheduled time, and when it is already due", () => {
    const inMinutes = (minutes: number) => new Date(Date.now() + minutes * 60_000).toISOString();
    expect(formatTimeUntil(inMinutes(-5))).toBe("due now");
    expect(formatTimeUntil(inMinutes(30))).toBe("in 30m");
    expect(formatTimeUntil(inMinutes(6 * 60))).toBe("in 6h");
    expect(formatTimeUntil(inMinutes(3 * 24 * 60))).toBe("in 3d");
    expect(formatTimeUntil(null)).toBe("—");
  });
});

describe("formatMetric", () => {
  it("respects the unit the backend reported", () => {
    expect(formatMetric(90.9, "percent")).toBe("90.9%");
    expect(formatMetric(-1.2, "percentage_points")).toBe("-1.2pp");
    expect(formatMetric(4, "count")).toBe("4");
    expect(formatMetric(5.839, "ratio")).toBe("5.84x");
    expect(formatMetric(5.63, "std_dev")).toBe("5.6σ");
    expect(formatMetric(930_600, "absolute")).toBe("$930.6K");
  });
});

describe("misc", () => {
  it("gives every model the name the picker uses", () => {
    expect(
      [
        "naive",
        "seasonal_naive",
        "holt_winters",
        "ets",
        "theta",
        "croston",
        "sarimax",
        "prophet",
        "gradient_boosting",
        "ensemble",
      ].map(humanizeModel),
    ).toEqual([
      "Naive",
      "Seasonal Naive",
      "Holt-Winters",
      "Auto-ETS",
      "Theta",
      "Croston",
      "SARIMAX",
      "Prophet",
      "Gradient Boosting",
      "Ensemble",
    ]);
  });

  it("title-cases a model it has no name for", () => {
    expect(humanizeModel("neural_prophet")).toBe("Neural Prophet");
    expect(humanizeModel("constructor")).toBe("Constructor");
    expect(humanizeModel(null)).toBe("—");
  });

  it("picks the article a number is spoken with", () => {
    expect([8, 11, 18, 80, 85, 89].map(articleFor)).toEqual(["an", "an", "an", "an", "an", "an"]);
    expect([1, 10, 50, 70, 90, 95, 99, 100, 110, 180].map(articleFor)).toEqual(
      Array.from({ length: 10 }, () => "a"),
    );
  });

  it("formats byte sizes", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2048)).toBe("2.0 KB");
    expect(formatBytes(21 * 1024 * 1024)).toBe("21.0 MB");
  });
});
