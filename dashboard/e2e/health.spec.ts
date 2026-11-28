import { expect, test } from "@playwright/test";

test.describe("health", () => {
  test("reports the platform's real health", async ({ page }) => {
    await page.goto("/health");
    await expect(page.getByRole("heading", { name: "Health", level: 1 })).toBeVisible();
    await expect(page.getByRole("group", { name: "Coordinator: ok" })).toBeVisible();
    await expect(page.getByRole("group", { name: "PostgreSQL: ok" })).toBeVisible();
    await expect(page.getByRole("group", { name: "Redis: ok" })).toBeVisible();
    await expect(page.getByRole("group", { name: "Scheduler: ok" })).toBeVisible();
    await expect(page.getByText(/answered in \d+ ms/)).toBeVisible();
  });

  test("shows node liveness settings and findings", async ({ page }) => {
    await page.goto("/health");
    await expect(page.getByText("Heartbeat every")).toBeVisible();
    await expect(page.getByText("5s", { exact: true }).first()).toBeVisible();
    await expect(page.getByText("Every node is reporting.")).toBeVisible();
    await expect(page.getByText("No node is overdue.")).toBeVisible();
    await expect(page.getByRole("table", { name: "Recent failures" }).getByRole("link", { name: "e2e-fails" })).toBeVisible();
  });
});
