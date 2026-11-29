import { describe, expect, it } from "vitest";

import {
  formatBytes,
  formatCores,
  formatDateTime,
  formatDuration,
  formatMiB,
  formatNumber,
  formatPercent,
  formatRelative,
  formatTime,
  percentOf,
  shortId,
  titleCase,
} from "@/lib/format";
import { refreshIntervalMs } from "@/lib/config";
import { cn } from "@/lib/utils";

describe("format", () => {
  it("formats percentages and tolerates missing values", () => {
    expect(formatPercent(42.456)).toBe("42%");
    expect(formatPercent(42.456, 1)).toBe("42.5%");
    expect(formatPercent(null)).toBe("-");
    expect(formatPercent(undefined)).toBe("-");
    expect(formatPercent(Number.NaN)).toBe("-");
  });

  it("formats memory across units", () => {
    expect(formatMiB(512)).toBe("512 MiB");
    expect(formatMiB(2048)).toBe("2.0 GiB");
    expect(formatMiB(2 * 1024 * 1024)).toBe("2.0 TiB");
    expect(formatMiB(null)).toBe("-");
  });

  it("formats cores without trailing zeros", () => {
    expect(formatCores(4)).toBe("4");
    expect(formatCores(1.5)).toBe("1.5");
    expect(formatCores(0.25)).toBe("0.25");
    expect(formatCores(null)).toBe("-");
  });

  it("formats byte counts", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2048)).toBe("2.0 KiB");
    expect(formatBytes(3 * 1024 * 1024)).toBe("3.0 MiB");
    expect(formatBytes(null)).toBe("-");
  });

  it("formats durations from milliseconds to hours", () => {
    expect(formatDuration(0.25)).toBe("250 ms");
    expect(formatDuration(12.34)).toBe("12.3 s");
    expect(formatDuration(125)).toBe("2m 5s");
    expect(formatDuration(3 * 3600 + 120)).toBe("3h 2m");
    expect(formatDuration(null)).toBe("-");
  });

  it("formats numbers and dates", () => {
    expect(formatNumber(1234567)).toBe("1,234,567");
    expect(formatNumber(null)).toBe("-");
    expect(formatDateTime(null)).toBe("-");
    expect(formatDateTime("not a date")).toBe("not a date");
    expect(formatDateTime("2026-01-15T12:00:00.000Z")).not.toBe("-");
    expect(formatTime(null)).toBe("-");
    expect(formatTime("garbage")).toBe("garbage");
    expect(formatTime("2026-01-15T12:00:00.000Z")).toMatch(/\d{2}:\d{2}:\d{2}/);
  });

  it("formats relative time in both directions", () => {
    const now = Date.parse("2026-01-15T12:00:00.000Z");
    const at = (seconds: number) => new Date(now + seconds * 1000).toISOString();
    expect(formatRelative(at(-2), now)).toBe("just now");
    expect(formatRelative(at(-30), now)).toBe("30s ago");
    expect(formatRelative(at(-300), now)).toBe("5m ago");
    expect(formatRelative(at(-7200), now)).toBe("2h ago");
    expect(formatRelative(at(-172800), now)).toBe("2d ago");
    expect(formatRelative(at(90), now)).toBe("1m from now");
    expect(formatRelative(null, now)).toBe("-");
    expect(formatRelative("nope", now)).toBe("nope");
  });

  it("shortens ids and cases labels", () => {
    expect(shortId("12345678-aaaa")).toBe("12345678");
    expect(shortId(null)).toBe("-");
    expect(titleCase("image_pull-failed")).toBe("Image pull failed");
  });

  it("computes bounded percentages", () => {
    expect(percentOf(1, 4)).toBe(25);
    expect(percentOf(5, 4)).toBe(100);
    expect(percentOf(1, 0)).toBe(0);
  });
});

describe("config and utils", () => {
  it("reads the refresh interval with a floor and a default", () => {
    expect(refreshIntervalMs("2500")).toBe(2500);
    expect(refreshIntervalMs("10")).toBe(1000);
    expect(refreshIntervalMs("abc")).toBe(5000);
    expect(refreshIntervalMs("")).toBe(5000);
  });

  it("merges class names with later tailwind classes winning", () => {
    expect(cn("p-2", false && "hidden", "p-4")).toBe("p-4");
  });
});
