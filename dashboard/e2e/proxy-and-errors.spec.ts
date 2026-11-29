import { expect, test } from "@playwright/test";

import { appAlert } from "./support";

test.describe("proxy and failure handling", () => {
  test("the browser never needs, sees or leaks the operator token", async ({ page, request }) => {
    const seen: string[] = [];
    page.on("request", (req) => {
      if (req.headers().authorization) seen.push(req.url());
    });
    await page.goto("/dashboard");
    await expect(page.getByRole("link", { name: /^Nodes online/ })).toBeVisible();
    expect(seen).toEqual([]);
    expect(await page.content()).not.toContain("dmo_");

    const direct = await request.get("/api/coordinator/tasks");
    expect(direct.status()).toBe(200);
    expect(JSON.stringify(direct.headers())).not.toContain("dmo_");
  });

  test("agent-facing operations are refused by the proxy", async ({ request }) => {
    for (const [method, route] of [
      ["POST", "/api/coordinator/nodes/register"],
      ["POST", "/api/coordinator/nodes/heartbeat"],
      ["POST", "/api/coordinator/tasks/00000000-0000-4000-8000-000000000000/result"],
      ["POST", "/api/coordinator/tasks/00000000-0000-4000-8000-000000000000/logs"],
      ["GET", "/api/coordinator/openapi.json"],
      ["GET", "/api/coordinator/nodes/register"],
    ] as const) {
      const response = await request.fetch(route, { method, data: {} });
      expect(response.status(), `${method} ${route}`).toBe(403);
      expect((await response.json()).error.code).toBe("NOT_ALLOWED");
    }
  });

  test("cross-site style submissions are refused before they reach the coordinator", async ({ request }) => {
    const body = JSON.stringify({ name: "csrf", image: "python:3.12-alpine" });
    const plain = await request.post("/api/coordinator/tasks", { data: body, headers: { "content-type": "text/plain" } });
    expect(plain.status()).toBe(415);
    const foreign = await request.post("/api/coordinator/tasks", {
      data: body,
      headers: { "content-type": "application/json", origin: "https://evil.example" },
    });
    expect(foreign.status()).toBe(403);
    expect((await foreign.json()).error.code).toBe("CROSS_SITE_REQUEST");
    const crossSite = await request.post("/api/coordinator/tasks", {
      data: body,
      headers: { "content-type": "application/json", "sec-fetch-site": "cross-site" },
    });
    expect(crossSite.status()).toBe(403);
  });
  test("a coordinator failure shows a meaningful error and recovers", async ({ page }) => {
    let failing = true;
    await page.route("**/api/coordinator/cluster/summary**", async (route) => {
      if (failing) {
        await route.fulfill({
          status: 503,
          contentType: "application/json",
          body: JSON.stringify({ error: { code: "SERVICE_UNAVAILABLE", message: "PostgreSQL is unavailable", details: [], correlation_id: "abc-123" } }),
        });
      } else {
        await route.continue();
      }
    });
    await page.goto("/dashboard");
    const alert = appAlert(page).first();
    await expect(alert).toContainText("The coordinator is degraded", { timeout: 20_000 });
    await expect(alert).toContainText("PostgreSQL is unavailable");
    await expect(alert).toContainText("abc-123");

    failing = false;
    await alert.getByRole("button", { name: "Retry" }).click();
    await expect(page.getByRole("link", { name: /^Nodes online/ })).toBeVisible();
  });

  test("an unreachable dashboard backend is reported, not hidden", async ({ page }) => {
    await page.route("**/api/coordinator/nodes**", (route) => route.abort("connectionrefused"));
    await page.goto("/nodes");
    await expect(appAlert(page)).toContainText("Coordinator unreachable", { timeout: 20_000 });
  });

  test("a response that breaks the contract is flagged", async ({ page }) => {
    await page.route("**/api/coordinator/scheduler/status", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ enabled: "yes" }) }),
    );
    await page.goto("/scheduler");
    await expect(appAlert(page).first()).toContainText("Unexpected response from the coordinator");
  });

  test("an unknown page shows the not-found state", async ({ page }) => {
    await page.goto("/no-such-page");
    await expect(page.getByText("Page not found")).toBeVisible();
  });
});
