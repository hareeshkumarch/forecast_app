import { formatCompact } from "@/lib/format";

const FALLBACK = {
  canvas: "#0e0e10",
  surface: "#161618",
  surfaceMuted: "#222225",
  border: "#212124",
  borderStrong: "#404045",
  textPrimary: "#e6e6e6",
  textSecondary: "#808080",
  textMuted: "#7c7c80",
  accent: "#e6e6e6",
  accentSoft: "#222225",
  accentHover: "#ffffff",
  accentDisabled: "#55555a",
  navy: "#7c8a9c",
  teal: "#1ab6ff",
  gold: "#ffab1a",
  sand: "#808080",
  cobalt: "#0167b9",
  aqua: "#009981",
  violet: "#8149f5",
  plum: "#b90194",
  orchid: "#b67cc3",
  positive: "#00ff6a",
  negative: "#f53d6b",
  warning: "#ffab1a",
} as const;

const VARIABLES: Record<keyof typeof FALLBACK, string> = {
  canvas: "--canvas",
  surface: "--surface",
  surfaceMuted: "--surface-muted",
  border: "--border",
  borderStrong: "--border-strong",
  textPrimary: "--text-primary",
  textSecondary: "--text-secondary",
  textMuted: "--text-muted",
  accent: "--accent",
  accentSoft: "--accent-soft",
  accentHover: "--accent-hover",
  accentDisabled: "--accent-disabled",
  navy: "--navy",
  teal: "--teal",
  gold: "--gold",
  sand: "--sand",
  cobalt: "--cobalt",
  aqua: "--aqua",
  violet: "--violet",
  plum: "--plum",
  orchid: "--orchid",
  positive: "--positive",
  negative: "--negative",
  warning: "--warning",
};

export type ChartPalette = Record<keyof typeof FALLBACK, string>;

export const dashboardBarMotion = {
  animationDuration: 210,
  animationDelay: (index: number) => Math.min(index, 8) * 10,
  animationEasing: "cubicOut",
  animationDurationUpdate: 140,
  animationThreshold: 120,
} as const;

export function chartColors(): ChartPalette {
  if (typeof window === "undefined" || typeof document === "undefined") {
    return { ...FALLBACK };
  }

  const styles = window.getComputedStyle(document.documentElement);
  const resolved = {} as ChartPalette;

  for (const [key, variable] of Object.entries(VARIABLES) as [
    keyof typeof FALLBACK,
    string,
  ][]) {
    resolved[key] = styles.getPropertyValue(variable).trim() || FALLBACK[key];
  }
  return resolved;
}

const CATEGORICAL_KEYS = [
  "accent",
  "teal",
  "gold",
  "cobalt",
  "aqua",
  "violet",
  "plum",
  "orchid",
] as const;

export function categoricalPalette(colors: ChartPalette = chartColors()): string[] {
  return CATEGORICAL_KEYS.map((key) => colors[key]);
}

const RAMP_KEYS = ["borderStrong", "textMuted", "textSecondary", "accent"] as const;

export function sequentialRamp(colors: ChartPalette = chartColors()): string[] {
  return RAMP_KEYS.map((key) => colors[key]);
}

export function sequentialRampVars(): string[] {
  return RAMP_KEYS.map((key) => `var(${VARIABLES[key]})`);
}

export function colorVar(key: keyof ChartPalette): string {
  return `var(${VARIABLES[key]})`;
}

export const ROUTE_MARKS = {
  model: { symbol: "circle", hollow: false, label: "Fitted" },
  fallback: { symbol: "diamond", hollow: true, label: "Baseline" },
} as const;

export type RouteKey = keyof typeof ROUTE_MARKS;

const FONT_FAMILY =
  'var(--font-geist-sans), ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif';

export function tooltipStyle(colors: ChartPalette = chartColors()) {
  return {
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderWidth: 1,
    padding: [8, 10] as [number, number],
    extraCssText: "border-radius:0;box-shadow:var(--shadow-popover);",
    textStyle: { fontFamily: FONT_FAMILY, fontSize: 11, color: colors.textPrimary },
  };
}

export function hatchedBar(colors: ChartPalette = chartColors(), ink?: string) {
  return {
    color: colors.surface,
    borderColor: ink ?? colors.textMuted,
    borderWidth: 1,
    decal: {
      symbol: "rect",
      symbolSize: 1,
      dashArrayX: [1, 0],
      dashArrayY: [1, 5],
      rotation: -Math.PI / 4,
      color: ink ?? colors.borderStrong,
    },
  };
}

export function splitLine(colors: ChartPalette = chartColors()) {
  return { show: true, lineStyle: { color: colors.border, width: 1, type: "solid" as const } };
}

export function axisLabel(colors: ChartPalette = chartColors()) {
  return { fontFamily: FONT_FAMILY, fontSize: 10, color: colors.textMuted };
}

export function axisLine(colors: ChartPalette = chartColors()) {
  return { show: true, lineStyle: { color: colors.border, width: 1 } };
}

export function axisValueFormatter(currency = true) {
  return (value: number): string => formatCompact(value, currency);
}

const HTML_ENTITIES: Record<string, string> = {
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
};

export function escapeHtml(text: string): string {
  return text.replace(/[&<>"']/g, (character) => HTML_ENTITIES[character] ?? character);
}

export function tooltipRow(
  color: string,
  label: string,
  value: string,
  colors: ChartPalette = chartColors(),
): string {
  return `
    <div style="display:flex;align-items:center;gap:6px;margin-top:3px;">
      <span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${color};"></span>
      <span style="color:${colors.textSecondary};">${escapeHtml(label)}</span>
      <span style="margin-left:auto;padding-left:14px;font-weight:600;color:${colors.textPrimary};">${escapeHtml(value)}</span>
    </div>`;
}

export function tooltipHeader(title: string, colors: ChartPalette = chartColors()): string {
  return `<div style="font-weight:600;color:${colors.textPrimary};font-size:11px;">${escapeHtml(title)}</div>`;
}
