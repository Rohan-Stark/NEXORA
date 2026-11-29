import "@testing-library/jest-dom/vitest";

import { cleanup } from "@testing-library/react";
import React from "react";
import { afterAll, afterEach, beforeAll, vi } from "vitest";

import { navigation } from "./navigation";
import { server } from "./server";

// jsdom has no layout, so Recharts' ResponsiveContainer would render nothing; give it a fixed size.
vi.mock("recharts", async (importOriginal) => {
  const actual = await importOriginal<typeof import("recharts")>();
  return {
    ...actual,
    ResponsiveContainer: ({ children }: { children: React.ReactElement }) =>
      React.createElement("div", { style: { width: 600, height: 300 } }, React.cloneElement(children, { width: 600, height: 300 } as object)),
  };
});

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: navigation.push, replace: navigation.replace, back: vi.fn(), refresh: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => navigation.pathname,
  useSearchParams: () => navigation.search,
  redirect: vi.fn(),
}));

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => {
  server.resetHandlers();
  cleanup();
  navigation.push.mockReset();
  navigation.replace.mockReset();
  navigation.pathname = "/dashboard";
  navigation.search = new URLSearchParams();
});
afterAll(() => server.close());
