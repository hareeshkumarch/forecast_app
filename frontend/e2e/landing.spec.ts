import { expect, test, type Page } from "@playwright/test";

const backgroundOf = (page: Page) =>
  page.evaluate(() => getComputedStyle(document.body).backgroundColor);

test("the landing page is the root and the app has moved to /dashboard", async ({ page }) => {
  await page.goto("/");

  await expect(page.getByRole("heading", { level: 1 })).toContainText("Demand forecasting");
  await expect(page.getByRole("heading", { name: "Overview" })).toBeHidden();
});

test("every call to action opens sign in, on the right tab", async ({ page }) => {
  await page.goto("/");

  for (const name of ["Get started free", "Start forecasting now", "Sign up"]) {
    await expect(page.getByRole("link", { name }).first()).toHaveAttribute(
      "href",
      "/signin?mode=signup",
    );
  }
  await expect(page.getByRole("link", { name: "Log in" })).toHaveAttribute("href", "/signin");
});

test("the workspace link opens the dashboard route", async ({ page }) => {
  await page.goto("/");

  await page.getByRole("link", { name: "Open workspace" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
});

test("it never scrolls sideways, at any width", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();

  const { scrollWidth, clientWidth } = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }));

  expect(scrollWidth).toBeLessThanOrEqual(clientWidth);
});

test("every section is readable once scrolled to", async ({ page }) => {
  await page.goto("/");

  for (const name of [/Fewer spreadsheets/, /isn't going to forecast itself/]) {
    const heading = page.getByRole("heading", { name });
    await heading.scrollIntoViewIfNeeded();
    await expect(heading).toBeVisible();
  }
  await expect(page.getByRole("heading", { level: 3 })).toHaveCount(3);
});

test("the header and primary call to action fit on the narrowest phones", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 800 });
  await page.goto("/");

  const cta = page.getByRole("link", { name: "Get started free" });
  await expect(cta).toBeVisible();
  expect(await cta.evaluate((node) => node.scrollHeight <= node.clientHeight)).toBe(true);

  const nav = page.getByRole("navigation", { name: "Primary" });
  const links = nav.getByRole("link");
  const boxes = await Promise.all([0, 1, 2].map((index) => links.nth(index).boundingBox()));
  expect(boxes.every((box) => box && box.x >= 0 && box.x + box.width <= 320)).toBe(true);
  const centers = boxes.flatMap((box) => box ? [box.y + box.height / 2] : []);
  expect(Math.max(...centers) - Math.min(...centers)).toBeLessThanOrEqual(1);
});

test("the workspace preview pairs real sample metrics with the forecast chart", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("4,190 units")).toBeVisible();
  await expect(page.getByText("1,260 units")).toBeVisible();
  await expect(page.getByRole("img", { name: /^Sample demand in units/ })).toBeVisible();
});

test("the page opens dark whatever the operating system prefers", async ({ browser }) => {
  const context = await browser.newContext({ colorScheme: "light" });
  const page = await context.newPage();
  await page.goto("/");

  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  expect(await backgroundOf(page)).toBe("rgb(14, 14, 16)");

  await context.close();
});

test("the theme control switches the page and is remembered", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  const dark = await backgroundOf(page);

  await page.getByRole("button", { name: "Switch between light and dark" }).click();

  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  expect(await backgroundOf(page)).not.toBe(dark);

  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
});

test("the choice made on the landing page is the one the dashboard opens in", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Switch between light and dark" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");

  await page.goto("/dashboard");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
});

test("with reduced motion the page is composed from the first paint", async ({ browser }) => {
  const context = await browser.newContext({ reducedMotion: "reduce" });
  const page = await context.newPage();
  await page.goto("/");

  const opacity = await page
    .getByRole("heading", { level: 1 })
    .evaluate((node) => getComputedStyle(node).opacity);
  expect(opacity).toBe("1");

  await context.close();
});
