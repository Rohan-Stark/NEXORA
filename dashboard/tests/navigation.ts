import { vi } from "vitest";

/** Shared, resettable stand-in for the Next.js router state that views read. */
export const navigation = {
  push: vi.fn(),
  replace: vi.fn(),
  pathname: "/dashboard",
  search: new URLSearchParams(),
};
