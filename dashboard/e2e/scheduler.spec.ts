import { expect, test } from "@playwright/test";

import { seedState } from "./support";

test.describe("scheduler", () => {
  test("shows status, weights and metrics from the live scheduler", async ({ page }) => {
    await page.goto("/scheduler");
    await expect(page.getByRole("heading", { name: "Scheduler", level: 1 })).toBeVisible();
    await expect(page.getByText("Running", { exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Scoring weights" })).toBeVisible();
    await expect(page.getByText("Placements succeeded")).toBeVisible();
    await expect(page.getByText(/Insufficient cpu \d+/)).toBeVisible();
    await expect(page.getByRole("img", { name: /Scheduler activity/ })).toBeVisible();
  });

  test("lists placement history and filters by outcome", async ({ page }) => {
    await page.goto("/scheduler");
    const table = page.getByRole("table", { name: /Scheduler placement decisions/ });
    await expect(table.getByRole("link", { name: "e2e-gpu-train" })).toBeVisible();
    await expect(table.getByRole("row", { name: /e2e-unschedulable/ }).getByText("Unschedulable", { exact: true })).toBeVisible();
    await page.getByLabel("Outcome").selectOption("unschedulable");
    await expect(table.getByRole("link", { name: "e2e-gpu-train" })).toHaveCount(0);
    await expect(table.getByRole("link", { name: "e2e-unschedulable" })).toBeVisible();
  });

  test("explains why a task could not be placed", async ({ page }) => {
    await page.goto("/scheduler");
    await page.getByRole("button", { name: /Explain placement of e2e-unschedulable/ }).click();
    const panel = page.getByRole("region", { name: "Placement explanation" });
    await expect(panel.getByText("e2e-alpha")).toBeVisible();
    await expect(panel.getByText(/rejected: .*insufficient_cpu/).first()).toBeVisible();
    await panel.getByRole("button", { name: "Close" }).click();
    await expect(page.getByRole("heading", { name: "Placement explanation" })).toHaveCount(0);
  });

  test("explains why a node was chosen, with score components", async ({ page }) => {
    const task = seedState().tasks.gpu;
    await page.goto(`/scheduler?task=${task?.id}`);
    const panel = page.getByRole("region", { name: "Placement explanation" });
    await expect(panel.getByText("e2e-beta").first()).toBeVisible();
    await expect(panel.getByText(/accepted, score/)).toBeVisible();
    await expect(panel.getByText(/rejected: .*gpu_required/).first()).toBeVisible();
  });
});
