import { expect, test } from "@playwright/test";

import { seedState } from "./support";

test.describe.configure({ mode: "serial" });

test.describe("tasks", () => {
  test("lists the seeded tasks with status, priority and node", async ({ page }) => {
    await page.goto("/tasks");
    const table = page.getByRole("table", { name: "Tasks" });
    for (const name of ["e2e-gpu-train", "e2e-mac-build", "e2e-fails", "e2e-running", "e2e-unschedulable"]) {
      await expect(table.getByRole("link", { name })).toBeVisible();
    }
    const gpuRow = table.getByRole("row", { name: /e2e-gpu-train/ });
    await expect(gpuRow.getByText("Success")).toBeVisible();
    await expect(gpuRow.getByRole("link", { name: "e2e-beta" })).toBeVisible();
    await expect(gpuRow).toContainText("80");
    await expect(table.getByRole("row", { name: /e2e-unschedulable/ }).getByText("Queued")).toBeVisible();
  });

  test("filters by status and by name", async ({ page }) => {
    await page.goto("/tasks");
    const table = page.getByRole("table", { name: "Tasks" });
    await page.getByLabel("Status", { exact: true }).selectOption("failed");
    await expect(table.getByRole("link", { name: "e2e-fails" })).toBeVisible();
    await expect(table.getByRole("link", { name: "e2e-gpu-train" })).toHaveCount(0);
    await page.getByRole("button", { name: "Clear filters" }).click();
    await page.getByLabel("Name (exact match)").fill("e2e-mac-build");
    await expect(table.getByRole("link", { name: "e2e-mac-build" })).toBeVisible();
    await expect(table.getByRole("link", { name: "e2e-fails" })).toHaveCount(0);
    await page.getByLabel("Name (exact match)").fill("no-such-task");
    await expect(page.getByText("No task matches these filters.")).toBeVisible();
  });

  test("a failed task shows its result, placement, history and logs", async ({ page }) => {
    const task = seedState().tasks.fail;
    await page.goto(`/tasks/${task?.id}`);
    await expect(page.getByRole("heading", { name: "e2e-fails", level: 1 })).toBeVisible();
    const result = page.getByRole("region", { name: "Result" });
    await expect(result.getByText("Did not succeed")).toBeVisible();
    await expect(result.getByText("process exited with code 1")).toBeVisible();
    await expect(page.getByRole("heading", { name: "Placement" })).toBeVisible();
    await expect(page.getByText("e2e-gamma").first()).toBeVisible();
    const history = page.getByRole("table", { name: "Task status transitions" });
    await expect(history.getByRole("row")).not.toHaveCount(1);
    await expect(page.getByRole("log")).toContainText("ZeroDivisionError");
  });

  test("a running task keeps streaming its logs", async ({ page }) => {
    const task = seedState().tasks.running;
    await page.goto(`/tasks/${task?.id}`);
    await expect(page.getByRole("log")).toContainText("serving requests");
    await expect(page.getByText(/stream complete|live/).first()).toBeVisible();
  });

  test("submitting the form creates a task the scheduler places", async ({ page }) => {
    await page.goto("/tasks/new");
    await page.getByLabel("Name", { exact: true }).fill("e2e-created");
    await page.getByLabel("Image").fill("python:3.12-alpine");
    await page.getByLabel("Command").fill("python\n-c\nprint('hello')");
    await page.getByLabel("Environment").fill("GREETING=hello");
    await page.getByLabel("CPU cores").fill("1");
    await page.getByLabel("Memory (MiB)").fill("256");
    await page.getByLabel("Priority").fill("90");
    await page.getByRole("button", { name: "Submit task" }).click();

    await expect(page).toHaveURL(/\/tasks\/[0-9a-f-]{36}$/);
    await expect(page.getByRole("heading", { name: "e2e-created", level: 1 })).toBeVisible();
    await expect(page.getByText("90").first()).toBeVisible();
    await expect(page.getByText("GREETING")).toBeVisible();
    await expect(page.getByRole("heading", { name: "Placement" })).toBeVisible();
    // the real scheduler places it within a cycle or two
    await expect(page.getByText(/Strategy spread/)).toBeVisible({ timeout: 20_000 });
  });

  test("the form validates before sending", async ({ page }) => {
    await page.goto("/tasks/new");
    await page.getByRole("button", { name: "Submit task" }).click();
    await expect(page.getByText("Name is required")).toBeVisible();
    await expect(page.getByText("Image is required")).toBeVisible();
    await page.getByLabel("Name", { exact: true }).fill("x");
    await page.getByLabel("Image").fill("bad image");
    await page.getByLabel("Priority").fill("101");
    await page.getByLabel("Environment").fill("NEXORA_X=1");
    await page.getByRole("button", { name: "Submit task" }).click();
    await expect(page.getByText("An image reference cannot contain whitespace")).toBeVisible();
    await expect(page.getByText("Names starting with NEXORA_ are reserved")).toBeVisible();
    await expect(page).toHaveURL(/\/tasks\/new$/);
  });

  test("the coordinator's own validation is shown on the field", async ({ page }) => {
    await page.goto("/tasks/new");
    await page.getByLabel("Name", { exact: true }).fill("e2e-bad-image");
    await page.getByLabel("Image").fill("UPPERCASE/Image");
    await page.getByRole("button", { name: "Submit task" }).click();
    await expect(page.getByRole("alert").filter({ hasText: /image|valid/i }).first()).toBeVisible();
    await expect(page).toHaveURL(/\/tasks\/new$/);
  });
});
