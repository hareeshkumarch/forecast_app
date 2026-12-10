import { expect, test, type Page } from "@playwright/test";

import { CORS, loadDashboard } from "./fixtures";

const VIEWPORTS = {
  phone: { width: 320, height: 760 },
  tablet: { width: 390, height: 844 },
  laptop: { width: 640, height: 360 },
  desktop: { width: 667, height: 375 },
};

const DATASET_NAME = "Retail demand history";

function expectWorkspaceFits(page: Page) {
  return expect.poll(() => page.getByRole("main").evaluate((main) => main.scrollWidth - main.clientWidth))
    .toBeLessThanOrEqual(1);
}

test.use({ hasTouch: true });

test("insights, filters and populated workspace controls fit in portrait and landscape", async ({ page }, testInfo) => {
  test.slow();
  const viewport = VIEWPORTS[testInfo.project.name as keyof typeof VIEWPORTS];
  await page.setViewportSize(viewport);
  await loadDashboard(page);

  const insights = page.getByRole("button", { name: /^Forecast insights/ });
  await expect(insights).toBeInViewport({ ratio: 1 });
  await insights.tap();
  await expect(page.getByRole("dialog", { name: "Forecast insights" })).toBeVisible();
  await page.keyboard.press("Escape");

  const filters = page.getByRole("button", { name: /^Filters/ });
  await filters.tap();
  const editor = page.getByRole("dialog");
  const preset = editor.getByRole("button", { name: "Next 3 months" });
  await preset.tap();
  await expect(filters).toHaveAccessibleName("Filters (active)");
  for (const label of ["From", "To"]) {
    const date = editor.getByLabel(label, { exact: true });
    await date.scrollIntoViewIfNeeded();
    await expect(date).toBeInViewport({ ratio: 1 });
  }
  const reset = editor.getByRole("button", { name: "Reset dashboard filters" });
  await reset.scrollIntoViewIfNeeded();
  await expect(reset).toBeInViewport({ ratio: 1 });
  await reset.tap();
  await expect(filters).toHaveAccessibleName("Filters");
  await page.keyboard.press("Escape");

  if (viewport.width < 640) {
    await expect(page.locator(".kpi-tile:visible")).toHaveCount(2);
    await expect(page.getByRole("heading", { name: "Forecast vs Actual" })).toBeInViewport();
    await page.getByRole("button", { name: "More metrics" }).tap();
    await expect(page.locator(".kpi-tile:visible")).toHaveCount(6);

    const summary = /\/api\/dashboard\/summary(?:\?|$)/;
    await page.route(summary, (route) => route.fulfill({
      headers: CORS,
      json: { run_id: null, has_data: false, kpis: [], breakdowns: [], currency_symbol: "$" },
    }));
    await page.reload();
    const upload = page.getByRole("button", { name: "Upload a file" });
    await expect(upload).toBeVisible();
    expect((await upload.boundingBox())?.height).toBeGreaterThanOrEqual(44);
    await page.unroute(summary);
  }

  await page.route(/\/api\/forecasts(?:\?|$)/, (route) => route.fulfill({
    headers: CORS,
    json: {
      total: 1,
      counts: { all: 1, completed: 1, active: 0, failed: 0 },
      rows: [{ id: "e2e-run", name: "Retail monthly demand forecast", status: "completed", frequency: "monthly", selected_model: "sarimax", horizon: 12 }],
    },
  }));
  await page.goto("/scenarios");
  const source = page.getByRole("combobox", { name: "Source forecast" });
  const volume = page.getByRole("slider", { name: "Demand / volume" });
  const exactVolume = page.getByRole("spinbutton", { name: "Demand / volume percentage" });
  await expect(source).toBeVisible();
  await expectWorkspaceFits(page);
  await exactVolume.fill("113");
  await exactVolume.press("Enter");
  await expect(volume).toHaveValue("113");
  expect((await volume.boundingBox())?.height).toBeGreaterThanOrEqual(28);

  const planner = page.getByRole("tab", { name: "Scenario planner" });
  const compare = page.getByRole("tab", { name: "Compare runs" });
  await planner.focus();
  await page.keyboard.press("ArrowRight");
  await expect(compare).toBeFocused();
  await expect(compare).toHaveAttribute("aria-selected", "true");
  await expect(planner).toHaveAttribute("tabindex", "-1");
  const panel = page.getByRole("tabpanel", { name: "Compare runs" });
  await expect(panel).toBeVisible();
  await expect(compare).toHaveAttribute("aria-controls", (await panel.getAttribute("id"))!);
  await page.keyboard.press("Tab");
  await expect(panel).toBeFocused();

  await page.route(/\/api\/connectors(?:\?|$)/, (route) => route.fulfill({
    headers: CORS,
    json: [{ id: "e2e-connector", name: "PostgreSQL retail data source", status: "connected", type: "postgresql", supports_import: true, last_tested_at: "2026-01-01T00:00:00Z" }],
  }));
  await page.goto("/connectors");
  const remove = page.getByRole("button", { name: "Remove", exact: true });
  await remove.scrollIntoViewIfNeeded();
  await expect(remove).toBeInViewport({ ratio: 1 });
  await expectWorkspaceFits(page);

  await page.route(/\/api\/datasets(?:\?|$)/, (route) => route.fulfill({
    headers: CORS,
    json: {
      total: 1, offset: 0, ready: 1, row_count: 500, file_size_bytes: 25_000,
      rows: [{
        id: "e2e-dataset",
        name: DATASET_NAME,
        status: "ready",
        original_filename: "retail-history.csv",
        target_column: "units",
        frequency: "monthly",
        row_count: 500,
        file_size_bytes: 25_000,
        date_range_start: "2023-01-01",
        date_range_end: "2025-12-01",
        created_at: "2026-01-01T00:00:00Z",
      }],
    },
  }));
  await page.goto("/datasets");
  const actions = page.getByRole("button", { name: "Actions for " + DATASET_NAME });
  await actions.scrollIntoViewIfNeeded();
  await expect(actions).toBeInViewport({ ratio: 1 });
  await expectWorkspaceFits(page);
  await actions.tap();
  await expect(page.getByRole("menuitem", { name: "Forecast", exact: true })).toBeVisible();
  await expect(page.getByRole("menuitem", { name: "Delete dataset" })).toBeVisible();
});
