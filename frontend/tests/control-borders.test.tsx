import { readFileSync } from "node:fs";
import { join } from "node:path";

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Input } from "@/components/ui/primitives";
import { Select } from "@/components/ui/select";

const CSS = readFileSync(join(__dirname, "..", "app", "globals.css"), "utf8");

const THEMES = {
  light: CSS.slice(CSS.indexOf(":root {"), CSS.indexOf("@media")),
  dark: CSS.slice(CSS.indexOf(':root[data-theme="dark"] {'), CSS.indexOf(':root[data-density="compact"]')),
};

const SURFACES = ["surface", "canvas", "surface-muted"];

function channels(theme: string, token: string): number[] {
  const hex = new RegExp(`--${token}:\\s*#([0-9a-f]{6});`, "i").exec(theme);
  if (hex) return [0, 2, 4].map((at) => parseInt(hex[1]!.slice(at, at + 2), 16));
  const rgb = new RegExp(`--${token}-rgb:\\s*(\\d+) (\\d+) (\\d+);`).exec(theme);
  if (!rgb) throw new Error(`--${token} is not declared`);
  return rgb.slice(1, 4).map(Number);
}

function luminance(rgb: number[]): number {
  const [red, green, blue] = rgb.map((value) => {
    const channel = value / 255;
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * red! + 0.7152 * green! + 0.0722 * blue!;
}

function contrast(theme: string, token: string, against: string): number {
  const [lighter, darker] = [luminance(channels(theme, token)), luminance(channels(theme, against))]
    .sort((a, b) => b - a);
  return (lighter! + 0.05) / (darker! + 0.05);
}

describe.each(Object.entries(THEMES))("control borders in the %s theme", (_name, theme) => {
  it.each(SURFACES)("stand out 3:1 against %s", (surface) => {
    expect(contrast(theme, "control-border", surface)).toBeGreaterThanOrEqual(3);
  });

  it("get stronger on hover, not weaker", () => {
    expect(contrast(theme, "text-muted", "surface")).toBeGreaterThan(
      contrast(theme, "control-border", "surface"),
    );
  });

  it("leave cards and dividers quiet", () => {
    expect(contrast(theme, "border", "surface")).toBeLessThan(1.5);
  });
});

describe("checkboxes", () => {
  it("are outlined with the control border", () => {
    expect(CSS).toMatch(/input\[type="radio"\] \{[^}]*border: 1px solid var\(--control-border\);/);
  });
});

describe("inputs and select triggers", () => {
  function controls() {
    render(
      <>
        <Input aria-label="Name" />
        <Select label="Frequency" value="daily" onChange={() => {}} options={[{ value: "daily", label: "Daily" }]} />
      </>,
    );
    return [screen.getByRole("textbox", { name: "Name" }), screen.getByRole("combobox", { name: "Frequency" })];
  }

  it("are both outlined with the control border", () => {
    for (const control of controls()) {
      expect(control).toHaveClass("border", "border-control-border", "hover:border-text-muted");
    }
  });

  it("show the same focus indication and never switch the outline off", () => {
    for (const control of controls()) {
      expect(control).toHaveClass("focus-visible:border-accent");
      expect(control.className).not.toMatch(/outline-none|ring-accent-soft/);
    }
    expect(CSS).toMatch(/:focus-visible \{\s*outline: 2px solid var\(--accent\);/);
  });
});
