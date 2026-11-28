import { readFileSync } from "node:fs";

import type { Locator, Page } from "@playwright/test";

import { SEED_FILE, type SeedState } from "./seed";

export function seedState(): SeedState {
  return JSON.parse(readFileSync(SEED_FILE, "utf-8")) as SeedState;
}

export function appAlert(page: Page): Locator {
  return page.locator('[role="alert"]:not(#__next-route-announcer__)');
}
