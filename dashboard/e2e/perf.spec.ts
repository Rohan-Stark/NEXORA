import { expect, test, type Page } from "@playwright/test";

import { COORDINATOR_URL, OPERATOR_TOKEN } from "./seed";
import { seedState } from "./support";

/**
 * Budgets: dashboard 2 s, every other page 500 ms, measured from navigation to the page's real content being
 * visible, on a warm server. The median of several loads is asserted so one slow sample (a garbage collection,
 * a busy machine) does not decide the result. E2E_PERF_FACTOR relaxes the budgets on a machine that is known to
 * be slower than a developer workstation (the budgets themselves are the product targets).
 */
const SAMPLES = 5;
const FACTOR = Number(process.env.E2E_PERF_FACTOR ?? 1);

function median(values: number[]): number {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.floor(sorted.length / 2)] ?? 0;
}

async function measure(page: Page, route: string, ready: () => Promise<void>): Promise<number[]> {
  await page.goto(route);
  await ready();
  const samples: number[] = [];
  for (let index = 0; index < SAMPLES; index += 1) {
    const started = Date.now();
    await page.goto(route);
    await ready();
    samples.push(Date.now() - started);
  }
  return samples;
}

test.describe("performance budgets", () => {
  const cases: { name: string; route: () => string; budget: number; ready: (page: Page) => () => Promise<void> }[] = [
    { name: "dashboard", route: () => "/dashboard", budget: 2000, ready: (page) => () => expect(page.getByRole("link", { name: /^Nodes online/ })).toBeVisible() },
    { name: "nodes", route: () => "/nodes", budget: 500, ready: (page) => () => expect(page.getByRole("link", { name: "e2e-alpha" })).toBeVisible() },
    { name: "tasks", route: () => "/tasks", budget: 500, ready: (page) => () => expect(page.getByRole("link", { name: "e2e-fails" })).toBeVisible() },
    { name: "node detail", route: () => `/nodes/${seedState().nodes.beta?.id}`, budget: 500, ready: (page) => () => expect(page.getByRole("heading", { name: "e2e-beta", level: 1 })).toBeVisible() },
    { name: "task detail", route: () => `/tasks/${seedState().tasks.fail?.id}`, budget: 500, ready: (page) => () => expect(page.getByRole("heading", { name: "e2e-fails", level: 1 })).toBeVisible() },
    { name: "scheduler", route: () => "/scheduler", budget: 500, ready: (page) => () => expect(page.getByRole("link", { name: "e2e-gpu-train" }).first()).toBeVisible() },
    { name: "health", route: () => "/health", budget: 500, ready: (page) => () => expect(page.getByRole("group", { name: "Coordinator: ok" })).toBeVisible() },
  ];

  for (const { name, route, budget, ready } of cases) {
    test(`${name} is ready within ${budget} ms (median of ${SAMPLES})`, async ({ page }) => {
      const samples = await measure(page, route(), ready(page));
      const middle = median(samples);
      test.info().annotations.push({ type: "ready-ms", description: `median ${middle}; samples ${samples.join(",")}` });
      console.log(`PERF ${name}: median ${middle} ms of [${samples.join(", ")}] (budget ${budget * FACTOR} ms)`);
      expect(middle).toBeLessThan(budget * FACTOR);
    });
  }

  test("coordinator read endpoints answer quickly", async ({ request }) => {
    const headers = { authorization: `Bearer ${OPERATOR_TOKEN}` };
    for (const route of ["/cluster/summary", "/nodes", "/tasks", "/scheduler/status", "/scheduler/history", "/health"]) {
      const samples: number[] = [];
      for (let index = 0; index < 20; index += 1) {
        const started = Date.now();
        const response = await request.get(`${COORDINATOR_URL}${route}`, { headers });
        expect(response.ok()).toBe(true);
        samples.push(Date.now() - started);
      }
      samples.sort((a, b) => a - b);
      const p95 = samples[Math.floor(samples.length * 0.95) - 1] ?? 0;
      console.log(`PERF api ${route}: p50 ${samples[10]} ms, p95 ${p95} ms`);
      expect(p95).toBeLessThan(250 * FACTOR);
    }
  });
});
