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

const ROUND_BY_DESIGN = /\brounded-(full|chip)\b/;

function roundedCorners(page: Page) {
  return page.evaluate(
    ({ selector, roundByDesign }) => {
      const label = (node: Element) =>
        `${node.tagName.toLowerCase()} "${(node.getAttribute("aria-label") ?? node.textContent ?? "").trim().slice(0, 40)}" ${getComputedStyle(node).borderRadius}`;
      const visible = [...document.querySelectorAll<HTMLElement>("body *")].filter(
        (node) => node.getClientRects().length > 0 && getComputedStyle(node).borderRadius !== "0px",
      );
      const pattern = new RegExp(roundByDesign);
      return [
        ...visible.filter((node) => node.matches(selector)),
        ...visible.filter(
          (node) => !node.matches(selector) && !pattern.test(node.getAttribute("class") ?? ""),
        ),
      ].map(label);
    },
    { selector: CONTROLS, roundByDesign: ROUND_BY_DESIGN.source },
  );
}

test("every button and panel on the landing page is square", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();

  expect(await roundedCorners(page)).toEqual([]);
});

test("every button, card and panel in the workspace is square", async ({ page }) => {
  await loadDashboard(page);
  expect(await roundedCorners(page)).toEqual([]);

  for (const route of ["/series", "/datasets", "/scenarios", "/connectors", "/account", "/settings"]) {
    await page.goto(route);
    await page.waitForLoadState("networkidle");
    expect(await roundedCorners(page), route).toEqual([]);
  }
});

test("menus and dialogs and everything in them are square", async ({ page }) => {
  await loadDashboard(page);

  await page.keyboard.press("ControlOrMeta+k");
  await expect(page.getByRole("dialog")).toBeVisible();
  expect(await roundedCorners(page)).toEqual([]);
  await page.keyboard.press("Escape");

  for (const name of ["New Forecast", "Upload Data"]) {
    await page.getByRole("button", { name }).first().click();
    await expect(page.getByRole("dialog")).toBeVisible();
    expect(await roundedCorners(page), name).toEqual([]);
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toBeHidden();
  }
});
