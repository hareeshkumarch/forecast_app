import { expect, test, type Page } from "@playwright/test";

import { loadDashboard } from "./fixtures";

const CONTROLS = [
  "button",
  "a",
  '[role="button"]',
  '[role="tab"]',
  '[role="radio"]',
  '[role="option"]',
  '[role="menuitem"]',
  "input",
  "select",
  "textarea",
].join(", ");

function roundedControls(page: Page) {
  return page.evaluate((selector) => {
    return [...document.querySelectorAll<HTMLElement>(selector)]
      .filter((node) => node.getClientRects().length > 0)
      .filter((node) => getComputedStyle(node).borderRadius !== "0px")
      .map(
        (node) =>
          `${node.tagName.toLowerCase()} "${(node.getAttribute("aria-label") ?? node.textContent ?? "").trim().slice(0, 40)}" ${getComputedStyle(node).borderRadius}`,
      );
  }, CONTROLS);
}

test("every button on the landing page is square", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();

  expect(await roundedControls(page)).toEqual([]);
});

test("every button in the workspace is square", async ({ page }) => {
  await loadDashboard(page);
  expect(await roundedControls(page)).toEqual([]);

  for (const route of ["/series", "/datasets", "/scenarios", "/connectors", "/account", "/settings"]) {
    await page.goto(route);
    await page.waitForLoadState("networkidle");
    expect(await roundedControls(page), route).toEqual([]);
  }
});

test("buttons inside menus and dialogs are square too", async ({ page }) => {
  await loadDashboard(page);

  await page.keyboard.press("ControlOrMeta+k");
  await expect(page.getByRole("dialog")).toBeVisible();
  expect(await roundedControls(page)).toEqual([]);
  await page.keyboard.press("Escape");

  for (const name of ["New Forecast", "Upload Data"]) {
    await page.getByRole("button", { name }).first().click();
    await expect(page.getByRole("dialog")).toBeVisible();
    expect(await roundedControls(page), name).toEqual([]);
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toBeHidden();
  }
});
