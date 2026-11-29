import path from "node:path";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  resolve: { alias: { "@": path.resolve(__dirname, "src") } },
  test: {
    environment: "jsdom",
    environmentOptions: { jsdom: { url: "http://localhost:3000" } },
    setupFiles: ["./tests/setup.ts"],
    include: ["tests/**/*.test.{ts,tsx}"],
    css: false,
    env: { NEXT_PUBLIC_REFRESH_INTERVAL_MS: "60000" },
    restoreMocks: true,
    testTimeout: 15_000,
    coverage: {
      provider: "v8",
      reporter: ["text-summary", "text", "html", "json-summary"],
      include: ["src/**/*.{ts,tsx}"],
      // App Router entry files only compose tested views; they are exercised end to end by Playwright.
      exclude: ["src/app/**", "src/**/*.d.ts"],
      thresholds: { lines: 80, statements: 80, functions: 80, branches: 75 },
    },
  },
});
