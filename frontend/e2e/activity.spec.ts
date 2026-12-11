import { expect, test, type Page } from "@playwright/test";

import { CORS, stubApi } from "./fixtures";

const NOW = "2026-12-11T10:00:00Z";

const ACTIVITY = {
  at: NOW,
  running: [
    {
      id: "run-live",
      name: "Weekly sales",
      status: "running",
      stage: "training",
      progress: 0.42,
      workspace: "Default",
      dataset: "Retail panel",
      started_by: "analyst@example.com",
      trigger: null,
      attempt: 1,
      created_at: "2026-12-11T09:58:00Z",
      started_at: "2026-12-11T09:58:30Z",
      heartbeat_at: "2026-12-11T09:59:55Z",
      completed_at: null,
      stalled: false,
      error_message: null,
    },
    {
      id: "run-stuck",
      name: "Store demand",
      status: "running",
      stage: "backtesting",
      progress: 0.7,
      workspace: "Retail EU",
      dataset: "EU stores",
      started_by: null,
      trigger: "schedule",
      attempt: 2,
      created_at: "2026-12-11T08:00:00Z",
      started_at: "2026-12-11T08:00:05Z",
      heartbeat_at: "2026-12-11T08:30:00Z",
      completed_at: null,
      stalled: true,
      error_message: null,
    },
  ],
  recent: [
    {
      id: "run-failed",
      name: "Category mix",
      status: "failed",
      stage: "failed",
      progress: 1,
      workspace: "Default",
      dataset: "Retail panel",
      started_by: "planner@example.com",
      trigger: null,
      attempt: 1,
      created_at: "2026-12-11T09:00:00Z",
      started_at: "2026-12-11T09:00:02Z",
      heartbeat_at: null,
      completed_at: "2026-12-11T09:05:00Z",
      stalled: false,
      error_message: "No rows left after filtering.",
    },
  ],
  syncs: [
    {
      id: "sync-1",
      connector: "Warehouse",
      dataset: "Retail panel",
      workspace: "Default",
      started_by: "analyst@example.com",
      running_since: "2026-12-11T09:59:40Z",
      last_success_at: "2026-12-11T09:00:00Z",
      consecutive_failures: 0,
    },
  ],
  people: [
    {
      id: "p1",
      email: "analyst@example.com",
      name: "Asha Analyst",
      role: "member",
      status: "approved",
      last_seen_at: "2026-12-11T09:59:30Z",
      online: true,
    },
    {
      id: "p2",
      email: "planner@example.com",
      name: null,
      role: "viewer",
      status: "approved",
      last_seen_at: "2026-12-11T08:00:00Z",
      online: false,
    },
  ],
};

const LOGS = {
  capacity: 2000,
  entries: [
    {
      id: 3,
      at: "2026-12-11T09:59:58Z",
      level: "ERROR",
      logger: "app.services.run_attempts",
      request_id: "a1b2c3d4e5f6",
      message: "Forecast run failed: No rows left after filtering.",
      exception: "Traceback (most recent call last):\nValueError: No rows left after filtering.",
    },
    {
      id: 2,
      at: "2026-12-11T09:59:57Z",
      level: "WARNING",
      logger: "app.services.sync_service",
      request_id: "-",
      message: "Connector Warehouse answered slowly (4.2s).",
      exception: null,
    },
    {
      id: 1,
      at: "2026-12-11T09:59:56Z",
      level: "INFO",
      logger: "app.core.middleware",
      request_id: "a1b2c3d4e5f6",
      message: "POST /api/forecasts -> 202 in 41ms",
      exception: null,
    },
  ],
};

async function openActivity(page: Page, me: Record<string, unknown>) {
  const logQueries: URLSearchParams[] = [];
  await stubApi(page);
  await page.route("**/api/auth/me", (route) =>
    route.fulfill({ status: 200, headers: CORS, contentType: "application/json", body: JSON.stringify(me) }),
  );
  await page.route("**/api/activity", (route) =>
    route.fulfill({ status: 200, headers: CORS, contentType: "application/json", body: JSON.stringify(ACTIVITY) }),
  );
  await page.route("**/api/activity/logs**", (route) => {
    logQueries.push(new URL(route.request().url()).searchParams);
    return route.fulfill({ status: 200, headers: CORS, contentType: "application/json", body: JSON.stringify(LOGS) });
  });
  await page.goto("/activity");
  return logQueries;
}

const ADMIN = { authenticated: true, status: "approved", role: "admin", is_admin: true, email: "admin@example.com" };
const MEMBER = { authenticated: true, status: "approved", role: "member", is_admin: false, email: "member@example.com" };

test("an administrator sees what is running, who is around and the server log", async ({ page }) => {
  const logQueries = await openActivity(page, ADMIN);

  await expect(page.getByRole("heading", { name: "Activity", level: 1 })).toBeVisible();
  await expect(page.locator('a[href="/activity"]').first()).toBeAttached();
  const running = page.locator("table").first();
  await expect(running.getByText("Weekly sales")).toBeVisible();
  await expect(running.getByText("analyst@example.com").first()).toBeVisible();
  await expect(running.getByText("Not reporting")).toBeVisible();
  await expect(running.getByText("Schedule")).toBeVisible();
  await expect(running.getByText("Sync from Warehouse")).toBeVisible();
  await expect(page.getByText("2 running · 0 queued · 1 not reporting · 1 syncing", { exact: false })).toBeVisible();

  await expect(page.getByText("Asha Analyst")).toBeVisible();
  await expect(page.getByText("1 signed in now", { exact: false })).toBeVisible();
  await expect(page.getByText("No rows left after filtering.").first()).toBeVisible();

  await expect(page.getByText("Forecast run failed: No rows left after filtering.")).toBeVisible();
  await expect(page.getByText("Connector Warehouse answered slowly (4.2s).")).toBeVisible();

  await page.getByRole("button", { name: "Pause" }).click();
  await expect(page.getByRole("button", { name: "Resume" })).toBeVisible();

  await page.getByLabel("Search the server log").fill("a1b2c3d4e5f6");
  await expect.poll(() => logQueries.at(-1)?.get("search")).toBe("a1b2c3d4e5f6");
});

test("the activity page is only offered to administrators", async ({ page }) => {
  await openActivity(page, MEMBER);

  await expect(page.getByText("Administrators only")).toBeVisible();
  await expect(page.getByText("Weekly sales")).toHaveCount(0);
  await expect(page.locator('a[href="/activity"]')).toHaveCount(0);
});
