import { expect, test } from "@playwright/test";

import { appAlert, seedState } from "./support";

test.describe("logs", () => {
  test("pick a task and read its output", async ({ page }) => {
    await page.goto("/logs");
    await expect(page.getByText("Choose a task above to read its logs.")).toBeVisible();
    await page.getByLabel("Task", { exact: true }).selectOption(seedState().tasks.fail?.id ?? "");
    await expect(page).toHaveURL(/\/logs\?task=/);
    await expect(page.getByRole("log")).toContainText("compiling module");
    await expect(page.getByRole("log")).toContainText("ZeroDivisionError");
  });

  test("opens straight from a task link and filters lines", async ({ page }) => {
    const task = seedState().tasks.fail;
    await page.goto(`/logs?task=${task?.id}`);
    const log = page.getByRole("log");
    await expect(log).toContainText("compiling module");

    await page.getByLabel("Level").selectOption("error");
    await expect(log).toContainText("ZeroDivisionError");
    await expect(log).not.toContainText("compiling module");

    await page.getByLabel("Level").selectOption("");
    await page.getByLabel("Stream").selectOption("stdout");
    await expect(log).toContainText("compiling module");
    await expect(log).not.toContainText("ZeroDivisionError");

    await page.getByLabel("Stream").selectOption("");
    await page.getByLabel("Search").fill("division");
    await expect(log.locator("mark")).toHaveText([/division/i, /division/i]);
    await page.getByLabel("Search").fill("no-such-text");
    await expect(page.getByText("No log lines")).toBeVisible();
  });

  test("a task without output says so", async ({ page }) => {
    const task = seedState().tasks.stuck;
    await page.goto(`/logs?task=${task?.id}`);
    await expect(page.getByText("No log lines")).toBeVisible();
  });

  test("an unknown task shows the coordinator's error", async ({ page }) => {
    await page.goto("/logs?task=00000000-0000-4000-8000-000000000000");
    await expect(appAlert(page)).toBeVisible();
  });
});
