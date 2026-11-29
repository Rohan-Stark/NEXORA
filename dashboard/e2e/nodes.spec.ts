import { expect, test } from "@playwright/test";

import { appAlert, seedState } from "./support";

test.describe("nodes", () => {
  test("lists every registered node with its real status and resources", async ({ page }) => {
    await page.goto("/nodes");
    const table = page.getByRole("table", { name: "Nodes registered with the coordinator" });
    for (const hostname of ["e2e-alpha", "e2e-beta", "e2e-gamma"]) {
      await expect(table.getByRole("link", { name: hostname })).toBeVisible();
    }
    const gamma = table.getByRole("row", { name: /e2e-gamma/ });
    await expect(gamma.getByText("Online")).toBeVisible();
    await expect(gamma.getByRole("progressbar", { name: "CPU of e2e-gamma" })).toHaveAttribute("aria-valuenow", "91");
    await expect(table.getByRole("row", { name: /e2e-beta/ }).getByText("NVIDIA L4")).toBeVisible();
  });

  test("filters by operating system, GPU and status", async ({ page }) => {
    await page.goto("/nodes");
    const table = page.getByRole("table", { name: "Nodes registered with the coordinator" });
    await page.getByLabel("Operating system").selectOption("macos");
    await expect(table.getByRole("link", { name: "e2e-gamma" })).toBeVisible();
    await expect(table.getByRole("link", { name: "e2e-alpha" })).toHaveCount(0);
    await page.getByRole("button", { name: "Clear filters" }).click();
    await page.getByLabel("GPU", { exact: true }).selectOption("yes");
    await expect(table.getByRole("link", { name: "e2e-beta" })).toBeVisible();
    await expect(table.getByRole("link", { name: "e2e-alpha" })).toHaveCount(0);
    await page.getByRole("button", { name: "Clear filters" }).click();
    await page.getByLabel("Status", { exact: true }).selectOption("offline");
    await expect(page.getByText("No node matches these filters.")).toBeVisible();
  });

  test("switches between the table and card layouts", async ({ page }) => {
    await page.goto("/nodes");
    await page.getByRole("tab", { name: "Cards" }).click();
    await expect(page.getByRole("link", { name: "e2e-alpha" })).toBeVisible();
    await expect(page.getByRole("progressbar", { name: "Memory" }).first()).toBeVisible();
  });

  test("shows a node's detail, allocation, history and tasks", async ({ page }) => {
    const beta = seedState().nodes.beta;
    await page.goto(`/nodes/${beta?.id}`);
    await expect(page.getByRole("heading", { name: "e2e-beta", level: 1 })).toBeVisible();
    await expect(page.getByText("NVIDIA L4").first()).toBeVisible();
    await expect(page.getByText("16", { exact: true }).first()).toBeVisible();
    await expect(page.getByRole("heading", { name: "Allocation" })).toBeVisible();
    await expect(page.getByRole("progressbar", { name: "CPU", exact: true })).toHaveAttribute("aria-valuenow", "55");
    await expect(page.getByRole("figure", { name: /Node utilisation history/ })).toBeVisible();
    const tasks = page.getByRole("table", { name: "Tasks" });
    await expect(tasks.getByRole("link", { name: "e2e-gpu-train" })).toBeVisible();
    await expect(tasks.getByRole("link", { name: "e2e-running" })).toBeVisible();
    await page.getByLabel("History window").selectOption({ label: "Last 15 minutes" });
    await expect(page.getByRole("figure", { name: /Node utilisation history/ })).toBeVisible();
  });

  test("an unknown node shows a not-found error with a retry", async ({ page }) => {
    await page.goto("/nodes/00000000-0000-4000-8000-000000000000");
    await expect(appAlert(page)).toContainText("Not found");
    await expect(page.getByRole("button", { name: "Retry" })).toBeVisible();
  });
});
