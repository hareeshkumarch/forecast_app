import { readFileSync } from "node:fs";
import { join } from "node:path";

import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AccuracyScatter } from "@/components/charts/accuracy-scatter";
import { categoricalPalette, chartColors } from "@/lib/chart-theme";
import type { SeriesRow } from "@/types/api";

const drawn = vi.hoisted(() => ({ options: [] as unknown[] }));

vi.mock("@/components/charts/echart", () => ({
  EChart: (props: { option: unknown }) => {
    drawn.options.push(props.option);
    return null;
  },
}));

const CSS = readFileSync(join(__dirname, "..", "app", "globals.css"), "utf8");

const THEMES = {
  light: CSS.slice(CSS.indexOf(":root {"), CSS.indexOf("@media")),
  dark: CSS.slice(CSS.indexOf(':root[data-theme="dark"] {'), CSS.indexOf(':root[data-density="compact"]')),
};

const SERIES_TOKENS = ["accent", "teal", "gold", "cobalt", "aqua", "violet", "plum", "orchid"];

const DICHROMACY = {
  protan: [
    [0.152286, 1.052583, -0.204868],
    [0.114503, 0.786281, 0.099216],
    [-0.003882, -0.048116, 1.051998],
  ],
  deutan: [
    [0.367322, 0.860646, -0.227968],
    [0.280085, 0.672501, 0.047413],
    [-0.01182, 0.04294, 0.968881],
  ],
};

type Rgb = [number, number, number];

function linear(channels: number[]): Rgb {
  return channels.map((value) => {
    const channel = value / 255;
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  }) as Rgb;
}

function token(theme: string, name: string): Rgb {
  const hex = new RegExp(`--${name}:\\s*#([0-9a-f]{6});`, "i").exec(theme);
  if (!hex) throw new Error(`--${name} is not a hex colour`);
  return linear([0, 2, 4].map((at) => parseInt(hex[1]!.slice(at, at + 2), 16)));
}

function surfaceOf(theme: string): Rgb {
  const channels = /--surface-rgb:\s*(\d+) (\d+) (\d+);/.exec(theme);
  if (!channels) throw new Error("--surface-rgb is not declared");
  return linear(channels.slice(1, 4).map(Number));
}

function seenWith(matrix: number[][], [red, green, blue]: Rgb): Rgb {
  return matrix.map((row) =>
    Math.min(1, Math.max(0, row[0]! * red + row[1]! * green + row[2]! * blue)),
  ) as Rgb;
}

function oklab([red, green, blue]: Rgb): Rgb {
  const l = Math.cbrt(0.4122214708 * red + 0.5363325363 * green + 0.0514459929 * blue);
  const m = Math.cbrt(0.2119034982 * red + 0.6806995451 * green + 0.1073969566 * blue);
  const s = Math.cbrt(0.0883024619 * red + 0.2817188376 * green + 0.6299787005 * blue);
  return [
    0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
    1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s,
  ];
}

function difference(a: Rgb, b: Rgb): number {
  const [left, right] = [oklab(a), oklab(b)];
  return 100 * Math.hypot(left[0] - right[0], left[1] - right[1], left[2] - right[2]);
}

function luminance([red, green, blue]: Rgb): number {
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
}

function everyPair(colours: Rgb[]): [Rgb, Rgb][] {
  return colours.flatMap((a, index) => colours.slice(index + 1).map((b): [Rgb, Rgb] => [a, b]));
}

describe("the categorical chart palette", () => {
  it("has a colour for every slice a donut may draw, with none repeated", () => {
    const palette = categoricalPalette(chartColors());

    expect(palette.length).toBeGreaterThanOrEqual(8);
    expect(new Set(palette).size).toBe(palette.length);
  });

  it("still opens with the ink, the blue and the gold", () => {
    const colors = chartColors();

    expect(categoricalPalette(colors).slice(0, 3)).toEqual([colors.accent, colors.teal, colors.gold]);
  });

  it("keeps the colours that mean good and bad for status", () => {
    const colors = chartColors();
    const palette = categoricalPalette(colors);

    expect(palette).not.toContain(colors.positive);
    expect(palette).not.toContain(colors.negative);
  });

  describe.each(Object.entries(THEMES))("in the %s theme", (_name, theme) => {
    const colours = SERIES_TOKENS.map((name) => token(theme, name));
    const surface = surfaceOf(theme);

    it("tells every pair apart with full colour vision", () => {
      for (const [a, b] of everyPair(colours)) expect(difference(a, b)).toBeGreaterThanOrEqual(15);
    });

    it.each(Object.entries(DICHROMACY))("tells every pair apart with %s vision", (_kind, matrix) => {
      for (const [a, b] of everyPair(colours)) {
        expect(difference(seenWith(matrix, a), seenWith(matrix, b))).toBeGreaterThanOrEqual(8);
      }
    });

    it("stands every colour 3:1 off the chart surface", () => {
      for (const colour of colours) {
        const [lighter, darker] = [luminance(colour), luminance(surface)].sort((a, b) => b - a);
        expect((lighter! + 0.05) / (darker! + 0.05)).toBeGreaterThanOrEqual(3);
      }
    });

    it("stays clear of the status green and red", () => {
      for (const status of ["positive", "negative"]) {
        for (const colour of colours.slice(3)) {
          expect(difference(colour, token(theme, status))).toBeGreaterThanOrEqual(15);
        }
      }
    });
  });
});

describe("the accuracy scatter legend", () => {
  function row(id: string, fitted: boolean): SeriesRow {
    return {
      id,
      label: id,
      status: fitted ? "forecast" : "fallback",
      accuracy_measured: fitted,
      wmape: 12,
      forecast_total: 1_000,
      value_at_risk: 120,
      model: fitted ? "theta" : null,
    } as unknown as SeriesRow;
  }

  it("draws each marker in the shape of its series", () => {
    render(<AccuracyScatter rows={[row("north", true), row("south", false)]} />);

    const option = drawn.options.at(-1) as {
      legend: { data: { name: string; icon: string }[] };
      series: { name: string; symbol: string }[];
    };

    expect(option.legend.data).toEqual([
      { name: "Fitted", icon: "circle" },
      { name: "Baseline", icon: "diamond" },
    ]);
    expect(option.legend.data.map((entry) => entry.icon)).toEqual(
      option.series.map((series) => series.symbol),
    );
  });
});
