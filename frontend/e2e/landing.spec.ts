import { expect, test, type Page } from "@playwright/test";

const backgroundOf = (page: Page) =>
  page.evaluate(() => getComputedStyle(document.body).backgroundColor);

const artworkOn = (page: Page) =>
  page.getByRole("img", { name: /three-dimensional demand forecast/i });

const artworkFingerprint = (page: Page) =>
  artworkOn(page).evaluate((canvas: HTMLCanvasElement) => {
    const pixels = canvas.getContext("2d")!.getImageData(0, 0, canvas.width, canvas.height).data;
    let value = 0;
    for (let index = 0; index < pixels.length; index += 52) {
      value = (Math.imul(value, 31) + pixels[index]!) >>> 0;
    }
    return value;
  });

async function movePointerAcrossArtwork(page: Page) {
  const artwork = artworkOn(page);
  const bounds = (await artwork.boundingBox())!;
  await artwork.hover({ position: { x: Math.round(bounds.width * 0.82), y: Math.round(bounds.height * 0.25) } });
}

test("the landing page is the root and the app has moved to /dashboard", async ({ page }) => {
  await page.goto("/");

  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Forecast demand. Plan what to order.");
  await expect(page.getByRole("heading", { name: "Overview" })).toBeHidden();
});

test("every call to action opens sign in, on the right tab", async ({ page }) => {
  await page.goto("/");

  const requests = page.getByRole("link", { name: "Request access" });
  await expect(requests).toHaveCount(3);
  for (const link of await requests.all()) {
    await expect(link).toHaveAttribute("href", "/signin?mode=signup");
  }
  const signIns = page.getByRole("link", { name: "Sign in" });
  await expect(signIns).toHaveCount(2);
  for (const link of await signIns.all()) {
    await expect(link).toHaveAttribute("href", "/signin");
  }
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

  for (const name of [/Fewer spreadsheets/, /Ready to forecast with your own data/]) {
    const heading = page.getByRole("heading", { name });
    await heading.scrollIntoViewIfNeeded();
    await expect(heading).toBeVisible();
  }
  await expect(page.getByRole("heading", { level: 3 })).toHaveText([
    "Connected data", "Model selection", "Accuracy you can check",
  ]);
});

test("the header and primary call to action fit on the narrowest phones", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 800 });
  await page.goto("/");

  const cta = page.getByRole("main").getByRole("link", { name: "Request access" }).first();
  await expect(cta).toBeVisible();
  expect(await cta.evaluate((node) => node.scrollHeight <= node.clientHeight)).toBe(true);

  const nav = page.getByRole("navigation", { name: "Primary" });
  const links = nav.getByRole("link");
  const boxes = await Promise.all([0, 1, 2].map((index) => links.nth(index).boundingBox()));
  expect(boxes.every((box) => box && box.x >= 0 && box.x + box.width <= 320)).toBe(true);
  const centers = boxes.flatMap((box) => box ? [box.y + box.height / 2] : []);
  expect(Math.max(...centers) - Math.min(...centers)).toBeLessThanOrEqual(1);
});

test("the home page draws actuals and forecast ranges in a responsive 3D view that keeps moving", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.goto("/");
  await expect(artworkOn(page)).toBeVisible();
  await expect.poll(() => artworkFingerprint(page)).not.toBe(0);
  await page.waitForTimeout(2200);
  const settled = await artworkFingerprint(page);
  await expect.poll(() => artworkFingerprint(page)).not.toBe(settled);
  await expect(artworkOn(page)).toHaveAccessibleName(/Apr actual 106.*May forecast 116, range 101 to 132/);
  const caption = page.locator("figcaption");
  await expect(caption).toBeVisible();
  await expect(caption).toHaveText("Sample sales in units · Jan–Apr actuals · May–Jul forecast");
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

test("reduced motion keeps the hero visible and the 3D forecast still", async ({ browser }) => {
  const context = await browser.newContext({ reducedMotion: "reduce" });
  const page = await context.newPage();
  await page.goto("/");

  const opacity = await page
    .getByRole("heading", { level: 1 })
    .evaluate((node) => getComputedStyle(node).opacity);
  expect(opacity).toBe("1");

  await expect.poll(() => artworkFingerprint(page)).not.toBe(0);
  const resting = await artworkFingerprint(page);
  await movePointerAcrossArtwork(page);
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  expect(await artworkFingerprint(page)).toBe(resting);

  await context.close();
});
