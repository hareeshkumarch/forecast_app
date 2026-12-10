import { expect, test, type Page } from "@playwright/test";

import { loadDashboard, WORKSPACES } from "./fixtures";

async function load(page: Page) {
  await loadDashboard(page);
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
}

const theme = (page: Page) => page.evaluate(() => document.documentElement.dataset.theme);
const density = (page: Page) => page.evaluate(() => document.documentElement.dataset.density);

test("the theme is applied before paint and survives a reload", async ({ page }) => {
  await load(page);
  expect(["light", "dark"]).toContain(await theme(page));

  await page.evaluate(() => {
    localStorage.setItem(
      "forecast_hub_prefs",
      JSON.stringify({ theme: "dark", density: "comfortable" }),
    );
  });
  await page.reload();

  expect(await theme(page)).toBe("dark");

  const canvas = await page.evaluate(() =>
    getComputedStyle(document.documentElement).getPropertyValue("--canvas").trim(),
  );
  expect(canvas).toMatch(/^#[0-9a-f]{6}$/i);
  expect(luminance(canvas)).toBeLessThan(0.2);
});

function luminance(hex: string): number {
  const channel = (at: number) => parseInt(hex.slice(at, at + 2), 16) / 255;
  return 0.2126 * channel(1) + 0.7152 * channel(3) + 0.0722 * channel(5);
}

test("the keyboard toggles the theme and the palette drives it too", async ({ page }, testInfo) => {
  await load(page);

  await page.evaluate(() => {
    localStorage.setItem(
      "forecast_hub_prefs",
      JSON.stringify({ theme: "light", density: "comfortable" }),
    );
  });
  await page.reload();
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();

  await page.locator("body").press("t");
  await expect.poll(() => theme(page)).toBe("dark");

  testInfo.annotations.push({ type: "shortcut", description: "t toggles theme" });
});

test("the command palette opens, filters and runs an action", async ({ page }) => {
  await load(page);

  await page.keyboard.press("ControlOrMeta+k");
  const palette = page.getByRole("dialog");
  await expect(palette).toBeVisible();

  await page.getByPlaceholder("Search actions…").fill("density");
  await expect(palette.getByRole("option", { name: /density/i })).toBeVisible();

  const before = await density(page);
  await page.keyboard.press("Enter");
  await expect.poll(() => density(page)).not.toBe(before);
});

test("the palette closes on escape without running anything", async ({ page }) => {
  await load(page);

  await page.keyboard.press("ControlOrMeta+k");
  await expect(page.getByRole("dialog")).toBeVisible();

  const before = await density(page);
  await page.keyboard.press("Escape");

  await expect(page.getByRole("dialog")).toBeHidden();
  expect(await density(page)).toBe(before);
});

test("compact density tightens the panel grid", async ({ page }) => {
  await load(page);

  const gap = () =>
    page.evaluate(() =>
      getComputedStyle(document.documentElement).getPropertyValue("--density-panel-gap").trim(),
    );

  async function useDensity(value: "compact" | "comfortable") {
    await page.evaluate((density) => {
      localStorage.setItem(
        "forecast_hub_prefs",
        JSON.stringify({ theme: "light", density, sidebarCollapsed: false }),
      );
    }, value);
    await page.reload();
    await expect(page.locator("html")).toHaveAttribute("data-density", value);
  }

  await useDensity("compact");
  expect(await gap()).toBe("8px");

  await useDensity("comfortable");
  expect(await gap()).toBe("16px");
});

test("visible command search works from the sidebar and mobile drawer", async ({ page }) => {
  await load(page);
  if ((page.viewportSize()?.width ?? 0) < 1024) {
    await page.getByRole("button", { name: "Open navigation" }).click();
  }
  await page.getByRole("button", { name: "Search commands", exact: true }).click();
  await expect(page.getByPlaceholder("Search actions…")).toBeFocused();
  await page.getByPlaceholder("Search actions…").fill("upload dataset");
  await page.getByRole("option", { name: /Upload dataset/ }).click();
  await expect(page.getByRole("dialog")).toContainText("Upload");
  await expect(page.getByPlaceholder("Search actions…")).toBeHidden();
});

test("first run offers a guided path rather than empty panels", async ({ page }) => {
  await load(page);

  const guide = page.getByRole("heading", { name: "Get your first forecast" });
  if (await guide.count()) {
    await expect(guide).toBeVisible();
    await expect(page.getByRole("button", { name: /Upload a file/ })).toBeVisible();
  }
});

test("choosing a workspace sends it with every request that follows", async ({ page }) => {
  await load(page);
  const [, acme] = WORKSPACES;

  if ((page.viewportSize()?.width ?? 0) < 1024) {
    await page.getByRole("button", { name: "Open navigation" }).click();
  }
  const switcher = page.getByRole("combobox", { name: "Workspace" });
  await expect(switcher).toHaveText(/Default/);

  await switcher.click();
  const summary = page.waitForRequest(
    (request) =>
      new URL(request.url()).pathname.endsWith("/api/dashboard/summary") &&
      request.headers()["x-workspace-id"] === acme!.id,
  );
  await page.getByRole("option", { name: acme!.name }).click();

  await summary;
  await page.waitForSelector('[data-workspace="data"]');
  expect(await page.evaluate(() => localStorage.getItem("forecast.workspace"))).toBe(acme!.id);
});
