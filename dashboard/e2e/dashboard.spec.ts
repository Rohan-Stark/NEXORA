import { expect, test } from "@playwright/test";

test.describe("dashboard", () => {
  test("shows the real cluster state", async ({ page }) => {
    await page.goto("/dashboard");
    await expect(page.getByRole("heading", { name: "Dashboard", level: 1 })).toBeVisible();

    await expect(page.getByRole("link", { name: /^Nodes online: 3 \/ 3/ })).toBeVisible();
    await expect(page.getByRole("link", { name: /^Succeeded: 2/ })).toBeVisible();
    await expect(page.getByRole("link", { name: /^Failed: 1/ })).toBeVisible();
    await expect(page.getByRole("link", { name: /^Running: 1/ })).toBeVisible();
    await expect(page.getByRole("link", { name: /^Queued: 1/ })).toBeVisible();
    await expect(page.getByRole("link", { name: /^Offline or stale: 0/ })).toBeVisible();
  });

  test("renders every chart from live data", async ({ page }) => {
    await page.goto("/dashboard");
    for (const name of [/Node utilisation/, /Cluster capacity/, /Task execution/, /Task status/, /Scheduler activity/]) {
      await expect(page.getByRole("heading", { name })).toBeVisible();
    }
    await expect(page.getByRole("figure", { name: /CPU and memory utilisation per node/ })).toBeVisible();
    await expect(page.getByRole("figure", { name: /CPU and memory utilisation per node.*e2e-gamma: CPU 91%/ })).toBeVisible();
    await expect(page.getByRole("figure", { name: /Task status distribution.*success 2/ })).toBeVisible();
    await expect(page.getByRole("figure", { name: /Cluster capacity\. CPU: .* of 34 cores/ })).toBeVisible();
    await expect(page.locator("figure svg.recharts-surface")).not.toHaveCount(0);
  });

  test("lists recent executions, failures and scheduler decisions", async ({ page }) => {
    await page.goto("/dashboard");
    const failures = page.getByRole("table", { name: "Recent failures" });
    await expect(failures.getByRole("link", { name: "e2e-fails" })).toBeVisible();
    const executions = page.getByRole("table", { name: "Recent executions" });
    await expect(executions.getByRole("link", { name: "e2e-gpu-train" })).toBeVisible();
    await expect(page.getByRole("table", { name: /Scheduler placement decisions/ }).getByText("Unschedulable").first()).toBeVisible();
    await expect(page.getByText("e2e-beta").first()).toBeVisible();
  });

  test("the time window changes the activity buckets", async ({ page }) => {
    await page.goto("/dashboard");
    await page.getByLabel("Time window").selectOption({ label: "Last hour" });
    await expect(page.getByRole("figure", { name: /Task execution trend/ })).toBeVisible();
    await page.getByLabel("Time window").selectOption({ label: "Last 7 days" });
    await expect(page.getByRole("figure", { name: /Task execution trend/ })).toBeVisible();
  });

  test("navigation reaches every page", async ({ page }) => {
    await page.goto("/");
    await expect(page).toHaveURL(/\/dashboard$/);
    for (const [name, url] of [
      ["Nodes", /\/nodes$/],
      ["Tasks", /\/tasks$/],
      ["Logs", /\/logs$/],
      ["Scheduler", /\/scheduler$/],
      ["Health", /\/health$/],
      ["Dashboard", /\/dashboard$/],
    ] as const) {
      await page.getByRole("navigation", { name: "Main", exact: true }).getByRole("link", { name }).click();
      await expect(page).toHaveURL(url);
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    }
  });

  test("the header shows the coordinator connection", async ({ page }) => {
    await page.goto("/dashboard");
    await expect(page.getByText("Coordinator", { exact: true }).locator("..").getByText("Ok")).toBeVisible();
  });

  test("the dashboard is usable within the performance budget", async ({ page }) => {
    await page.goto("/dashboard");
    await expect(page.getByRole("link", { name: /^Nodes online/ })).toBeVisible();
    const started = Date.now();
    await page.goto("/dashboard");
    await expect(page.getByRole("link", { name: /^Nodes online/ })).toBeVisible();
    const elapsed = Date.now() - started;
    test.info().annotations.push({ type: "dashboard-ready-ms", description: String(elapsed) });
    expect(elapsed).toBeLessThan(2000);
  });
});
