import { expect, test, type Locator, type Page } from "@playwright/test";

import { CORS, loadDashboard } from "./fixtures";

function compact(page: Page) {
  return (page.viewportSize()?.width ?? 0) < 1280;
}

async function chooseScenario(page: Page, name: string, previous: string) {
  if (compact(page)) {
    await page.getByRole("button", { name: /^Filters/ }).click();
    await page.getByRole("combobox", { name: "Scenario" }).click();
    await page.getByRole("option", { name: new RegExp(name) }).click();
    await expect(page.getByRole("combobox", { name: "Scenario" })).toContainText(name);
    await page.keyboard.press("Escape");
  } else {
    await page.getByRole("button", { name: previous, exact: true }).click();
    await page.getByRole("menuitemradio", { name: new RegExp(name) }).click();
  }
}

test("the expanded chart, tooltip and forecast row show the selected scenario", async ({ page }) => {
  await loadDashboard(page);
  const dialog = page.getByRole("dialog");
  let selected = "Base Case";

  for (const [scenario, value] of [["Base Case", "$1.3K"], ["Best Case", "$1.4K"], ["Worst Case", "$1.2K"]] as const) {
    if (scenario !== selected) await chooseScenario(page, scenario, selected);
    selected = scenario;

    await page.getByRole("button", { name: "Enlarge forecast vs actual" }).click();
    await expect(dialog).toContainText("E2E run · " + scenario);
    await expect(dialog.getByRole("row", { name: /2026-08-01/ }).getByRole("cell").nth(2)).toHaveText(value);

    const chart = dialog.getByRole("img", { name: "Forecast versus actual, enlarged" });
    const canvas = chart.locator("canvas").first();
    await expect(canvas).toBeVisible();
    const bounds = (await canvas.boundingBox())!;
    await expect(async () => {
      await canvas.hover({ position: { x: 50 + (bounds.width - 78) * 7 / 9, y: bounds.height / 2 } });
      await expect(chart.getByText("Aug 2026", { exact: true })).toBeVisible({ timeout: 1_000 });
      await expect(chart.getByText("Forecast", { exact: true }).locator("..")).toContainText(value);
    }).toPass({ timeout: 5_000 });
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
  }
});

test("offscreen charts keep their space and mount once when scrolled into view", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await loadDashboard(page);
  const forecast = page.getByRole("img", { name: "Forecast versus actual over time" });
  const accuracy = page.getByRole("img", { name: /^Forecast accuracy and bias/ });
  await expect(forecast.locator("canvas").first()).toBeVisible();
  await expect(accuracy).not.toBeInViewport();
  await expect(accuracy.locator("canvas")).toHaveCount(0);
  const height = await accuracy.evaluate((node) => node.clientHeight);
  expect(height).toBeGreaterThan(0);

  await accuracy.scrollIntoViewIfNeeded();
  const canvas = accuracy.locator("canvas").first();
  await expect(canvas).toBeVisible();
  expect(await accuracy.evaluate((node) => node.clientHeight)).toBe(height);
  const original = await canvas.elementHandle();
  await forecast.scrollIntoViewIfNeeded();
  await expect(accuracy).not.toBeInViewport();
  await accuracy.scrollIntoViewIfNeeded();
  expect(await canvas.evaluate((node, initial) => node === initial, original)).toBe(true);
});

test("clicking a chart itself enlarges it, every time, without hunting for the icon", async ({ page }) => {
  await loadDashboard(page);
  const dialog = page.getByRole("dialog");

  for (const name of ["Forecast versus actual over time", /^Forecast by /, /^(Forecast accuracy and bias|How wide the forecast range)/]) {
    const chart = page.getByRole("img", { name }).first();
    await chart.scrollIntoViewIfNeeded();
    await expect(chart.locator("canvas").first()).toBeVisible();
    for (let attempt = 0; attempt < 3; attempt++) {
      await chart.locator("canvas").first().click({ position: { x: 40, y: 40 } });
      await expect(dialog).toBeVisible();
      await expect(dialog.getByRole("img").first().locator("canvas").first()).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(dialog).toBeHidden();
    }
  }
});

test("date drafts validate before requests and the editor stays open during refresh", async ({ page }) => {
  await loadDashboard(page);
  let releaseRefresh = () => {};
  const refresh = new Promise<void>((resolve) => { releaseRefresh = resolve; });
  const requestedRanges: [string | null, string | null][] = [];
  await page.route(/\/api\/dashboard\/summary\?/, async (route) => {
    const { searchParams } = new URL(route.request().url());
    if (route.request().method() === "GET" && (searchParams.has("start") || searchParams.has("end"))) {
      requestedRanges.push([searchParams.get("start"), searchParams.get("end")]);
      await refresh;
    }
    await route.fallback();
  });

  const trigger = page.getByRole("button", { name: compact(page) ? /^Filters/ : /^Forecast window,/ });
  await trigger.click();
  const editor = page.getByRole("dialog");
  const from = editor.getByLabel("From", { exact: true });
  const to = editor.getByLabel("To", { exact: true });
  const apply = editor.getByRole("button", { name: "Apply dates" });

  try {
    await from.fill("2026-06-01");
    await to.fill("2025-01-01");
    await expect(editor.getByRole("alert")).toHaveText("From must be on or before To.");
    await expect(apply).toBeDisabled();
    expect(requestedRanges).toEqual([]);

    await to.fill("2026-08-01");
    await expect(editor.getByRole("alert")).toBeHidden();
    expect(requestedRanges).toEqual([]);
    await apply.click();
    await expect.poll(() => requestedRanges).toEqual([["2026-06-01", "2026-08-01"]]);
    await expect(editor).toBeVisible();
    await expect(from).toHaveValue("2026-06-01");
    await expect(to).toHaveValue("2026-08-01");
  } finally {
    releaseRefresh();
  }

  await expect(page.locator('[data-workspace="data"]')).toBeVisible();
  await expect(editor).toBeVisible();
  if (compact(page)) {
    await expect(trigger).toHaveAccessibleName("Filters (active)");
  } else {
    await page.keyboard.press("Escape");
  }
  await page.getByRole("button", { name: "Reset dashboard filters" }).click();
  await expect(page.locator('[data-workspace="data"]')).toBeVisible();
  if (compact(page)) {
    await expect(editor).toBeVisible();
    await expect(from).toHaveValue("");
    await expect(to).toHaveValue("");
    await expect(trigger).toHaveAccessibleName("Filters");
  } else {
    await trigger.click();
    await from.fill("2026-06-01");
    await apply.click();
    await expect(trigger).toHaveAccessibleName("Forecast window, From Jun 2026");
  }
});

test("escaping each dashboard dialog or drawer returns focus to its opener", async ({ page }) => {
  await loadDashboard(page);
  const dialog = page.getByRole("dialog");
  const openers = [
    page.getByRole("button", { name: "Upload data", exact: true }),
    page.getByRole("button", { name: "New forecast", exact: true }),
    page.getByRole("button", { name: "Enlarge forecast vs actual", exact: true }),
  ];
  const width = page.viewportSize()?.width ?? 0;
  if (width < 1024) openers.push(page.getByRole("button", { name: "Open navigation" }));
  if (width < 1440) openers.push(page.getByRole("button", { name: /^Forecast insights/ }));

  for (const opener of openers) {
    await expect(opener).toBeEnabled();
    await opener.focus();
    await page.keyboard.press("Enter");
    await expect(dialog).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
    await expect(opener).toBeFocused();
  }

  if (width < 1024) {
    const navigation = page.getByRole("button", { name: "Open navigation" });
    await navigation.press("Enter");
    await expect(dialog).toBeVisible();
    await page.setViewportSize({ width: 1024, height: page.viewportSize()!.height });
    await expect(dialog).toBeHidden();
    await expect(page.getByRole("main")).toBeFocused();
  }
});

test("a CSV export failure leaves the chosen scenario open and can be retried", async ({ page }) => {
  await loadDashboard(page);
  await chooseScenario(page, "Worst Case", "Base Case");
  let attempts = 0;
  await page.route(/\/api\/exports\/[^/?]+\?format=csv/, async (route) => {
    if (route.request().method() === "OPTIONS") return route.fallback();
    attempts += 1;
    return attempts === 1
      ? route.fulfill({
          status: 503,
          headers: CORS,
          json: { error: { code: "unavailable", message: "The export service is busy." } },
        })
      : route.fulfill({
          headers: {
            ...CORS,
            "access-control-expose-headers": "Content-Disposition",
            "content-disposition": "attachment; filename*=UTF-8''Forecast%20report.csv",
          },
          contentType: "text/csv",
          body: "period,forecast\n2026-08-01,1190\n",
        });
  });

  await page.getByRole("button", { name: "Export" }).click();
  await page.getByRole("menuitem", { name: /^CSV/ }).click();
  await expect(page.getByRole("alert").filter({ hasText: "Couldn't export CSV" })).toContainText("The export service is busy.");
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await expect(page.getByRole("button", { name: compact(page) ? "Filters (active)" : "Worst Case" })).toBeVisible();

  const downloading = page.waitForEvent("download");
  await page.getByRole("button", { name: "Retry", exact: true }).click();
  expect((await downloading).suggestedFilename()).toBe("Forecast report.csv");
  expect(attempts).toBe(2);
  await expect(page).toHaveURL(/\/dashboard$/);
});

async function renderedContrast(locator: Locator) {
  await expect(locator).toBeVisible();
  return locator.evaluate((node) => {
    function channels(value: string) {
      return value.match(/[\d.]+/g)?.map(Number) ?? [];
    }

    function luminance(rgb: number[]) {
      const weights = [0.2126, 0.7152, 0.0722];
      return rgb.slice(0, 3).reduce((total, value, index) => {
        const channel = value / 255;
        const linear = channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
        return total + linear * weights[index]!;
      }, 0);
    }

    const layers: number[][] = [];
    for (let element: Element | null = node; element; element = element.parentElement) {
      const fill = channels(getComputedStyle(element).backgroundColor);
      layers.push(fill);
      if ((fill[3] ?? 1) === 1) break;
    }
    const ground = layers.reverse().reduce((background, fill) => {
      const alpha = fill[3] ?? 1;
      return background.map((channel, index) => (fill[index] ?? 0) * alpha + channel * (1 - alpha));
    }, [255, 255, 255]);
    const text = luminance(channels(getComputedStyle(node).color));
    const background = luminance(ground);
    return (Math.max(text, background) + 0.05) / (Math.min(text, background) + 0.05);
  });
}

test("dashboard metric, model and insight text meet AA contrast in both themes", async ({ page }) => {
  await loadDashboard(page);
  for (const theme of ["light", "dark"]) {
    await page.evaluate((choice) => {
      localStorage.setItem("forecast_hub_prefs", JSON.stringify({ theme: choice, density: "comfortable" }));
    }, theme);
    await page.reload();
    await expect(page.locator("html")).toHaveAttribute("data-theme", theme);

    const metric = page.getByText("+20%", { exact: true }).first();
    const model = page.getByText(/^Model: SARIMAX$/i);
    expect(await renderedContrast(metric), theme + " forecast delta").toBeGreaterThanOrEqual(4.5);
    expect(await renderedContrast(model), theme + " model label").toBeGreaterThanOrEqual(4.5);

    const insights = page.getByRole("button", { name: /^Forecast insights/ });
    const hasDrawer = await insights.isVisible();
    if (hasDrawer) await insights.click();
    const rail = page.getByRole(hasDrawer ? "dialog" : "complementary", { name: "Forecast insights" });
    const warning = rail.getByText("Review · Uncertainty", { exact: true });
    expect(await renderedContrast(warning), theme + " uncertainty label").toBeGreaterThanOrEqual(4.5);
  }
});
