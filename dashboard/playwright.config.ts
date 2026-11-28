import path from "node:path";

import { defineConfig, devices } from "@playwright/test";

const dashboardPort = Number(process.env.E2E_DASHBOARD_PORT ?? 3100);
const coordinatorPort = Number(process.env.E2E_COORDINATOR_PORT ?? 18000);
const python =
  process.env.E2E_PYTHON ??
  path.resolve(__dirname, "..", ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
const OPERATOR_TOKEN = "dmo_" + "e2eoper".repeat(6);

export default defineConfig({
  testDir: "./e2e",
  testMatch: "**/*.spec.ts",
  globalSetup: "./e2e/global-setup.ts",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 45_000,
  expect: { timeout: 10_000 },
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    baseURL: `http://127.0.0.1:${dashboardPort}`,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } }],
  webServer: [
    {
      // a real coordinator on a throwaway database; needs NEXORA_TEST_DATABASE_URL and NEXORA_TEST_REDIS_URL
      command: `"${python}" e2e/coordinator.py`,
      url: `http://127.0.0.1:${coordinatorPort}/health`,
      reuseExistingServer: false,
      timeout: 120_000,
      env: { E2E_COORDINATOR_PORT: String(coordinatorPort) },
    },
    {
      // the production build of the dashboard (run `npm run build` first)
      command: `npx next start -p ${dashboardPort}`,
      url: `http://127.0.0.1:${dashboardPort}/dashboard`,
      reuseExistingServer: false,
      timeout: 120_000,
      env: {
        NEXORA_COORDINATOR_URL: `http://127.0.0.1:${coordinatorPort}`,
        NEXORA_OPERATOR_TOKEN: OPERATOR_TOKEN,
        NEXT_PUBLIC_REFRESH_INTERVAL_MS: "2000",
      },
    },
  ],
});
