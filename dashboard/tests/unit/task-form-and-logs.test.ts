import { describe, expect, it, vi } from "vitest";

import { mapServerProblems, parseCommand, parseEnvironment, toSubmission, TASK_FORM_DEFAULTS } from "@/lib/task-form";
import { taskFormSchema } from "@/lib/schemas";
import { fetchLogIncrement, flattenPages, type LogStreamData } from "@/hooks/queries";
import type { LogPage } from "@/lib/schemas";
import { makeLog } from "../fixtures";

describe("task form conversion", () => {
  it("turns lines into an argv list or null", () => {
    expect(parseCommand("python\n -c \n\nprint(1)")).toEqual(["python", "-c", "print(1)"]);
    expect(parseCommand("  \n")).toBeNull();
  });

  it("parses KEY=value lines, keeping '=' inside values", () => {
    expect(parseEnvironment("A=1\nB=x=y\n\nBAD\n=nokey")).toEqual({ A: "1", B: "x=y" });
  });

  it("builds the API payload", () => {
    const values = taskFormSchema.parse({
      ...TASK_FORM_DEFAULTS,
      name: "job",
      image: "alpine:3",
      command: "echo\nhi",
      environment: "K=v",
      gpu: true,
      gpu_model: "L4",
      os_type: "linux",
      priority: "7",
    });
    expect(toSubmission(values)).toEqual({
      name: "job",
      image: "alpine:3",
      command: ["echo", "hi"],
      environment: { K: "v" },
      required_resources: { cpu_cores: 1, memory_mib: 512, gpu: true, gpu_model: "L4", os_type: "linux" },
      timeout_seconds: 3600,
      max_attempts: 1,
      priority: 7,
    });
  });

  it("sends null for 'any' OS and for a GPU model without a GPU", () => {
    const values = taskFormSchema.parse({ ...TASK_FORM_DEFAULTS, name: "j", image: "a:1" });
    const payload = toSubmission(values);
    expect(payload.required_resources.os_type).toBeNull();
    expect(payload.required_resources.gpu_model).toBeNull();
    expect(payload.command).toBeNull();
  });
});

describe("mapServerProblems", () => {
  const known = ["name", "image", "cpu_cores", "priority"];

  it("maps coordinator validation details onto form fields", () => {
    const result = mapServerProblems(
      [
        { field: "image", problem: "is not a valid Docker image reference" },
        { field: "required_resources.cpu_cores", problem: "must be positive" },
        { field: "something_else", problem: "bad" },
        { problem: "general" },
        "junk",
        { field: "x" },
      ],
      known,
    );
    expect(result.fields).toEqual([
      { field: "image", message: "is not a valid Docker image reference" },
      { field: "cpu_cores", message: "must be positive" },
    ]);
    expect(result.other).toEqual(["something_else: bad", "general"]);
  });

  it("ignores non-list details", () => {
    expect(mapServerProblems(undefined, known)).toEqual({ fields: [], other: [] });
  });
});

function pageOf(entries: number[], attempt = 1, complete = false): LogPage {
  return {
    task_id: "t",
    attempt,
    entries: entries.map((seq) => makeLog(seq)),
    next_after_seq: entries.length ? Math.max(...entries) : -1,
    truncated: false,
    complete,
  };
}

describe("fetchLogIncrement", () => {
  it("reads from the start, then only what is new", async () => {
    const fetchPage = vi.fn(async (after: number) => pageOf(after < 0 ? [0, 1] : [2, 3]));
    const first = await fetchLogIncrement("t", undefined, undefined, fetchPage);
    expect(first.entries.map((entry) => entry.seq)).toEqual([0, 1]);
    expect(first.nextAfterSeq).toBe(1);

    const second = await fetchLogIncrement("t", undefined, first, fetchPage);
    expect(fetchPage).toHaveBeenLastCalledWith(1);
    expect(second.entries.map((entry) => entry.seq)).toEqual([0, 1, 2, 3]);
  });

  it("keeps the earlier lines when nothing new arrived and reports completion", async () => {
    const previous: LogStreamData = { taskId: "t", attempt: 1, entries: [makeLog(0)], nextAfterSeq: 0, truncated: false, complete: false };
    const result = await fetchLogIncrement("t", undefined, previous, async () => ({ ...pageOf([], 1, true), next_after_seq: 0 }));
    expect(result.entries).toHaveLength(1);
    expect(result.complete).toBe(true);
  });

  it("starts over when a newer attempt begins", async () => {
    const previous: LogStreamData = { taskId: "t", attempt: 1, entries: [makeLog(0), makeLog(1)], nextAfterSeq: 1, truncated: false, complete: false };
    const fetchPage = vi.fn(async (after: number) => (after === 1 ? pageOf([0], 2) : pageOf([0, 1, 2], 2)));
    const result = await fetchLogIncrement("t", undefined, previous, fetchPage);
    expect(result.attempt).toBe(2);
    expect(result.entries.map((entry) => entry.seq)).toEqual([0, 1, 2]);
    expect(fetchPage.mock.calls.map((call) => call[0])).toEqual([1, -1]);
  });

  it("discards earlier lines when a different attempt is requested", async () => {
    const previous: LogStreamData = { taskId: "t", attempt: 1, entries: [makeLog(0)], nextAfterSeq: 0, truncated: false, complete: true };
    const fetchPage = vi.fn(async () => pageOf([0, 1], 3));
    const result = await fetchLogIncrement("t", 3, previous, fetchPage);
    expect(fetchPage).toHaveBeenCalledWith(-1);
    expect(result.entries).toHaveLength(2);
  });

  it("pages through a large backlog", async () => {
    const full = Array.from({ length: 1000 }, (_, index) => index);
    const fetchPage = vi.fn(async (after: number) => (after < 0 ? pageOf(full) : pageOf([1000, 1001])));
    const result = await fetchLogIncrement("t", undefined, undefined, fetchPage);
    expect(fetchPage).toHaveBeenCalledTimes(2);
    expect(result.entries).toHaveLength(1002);
  });
});

describe("flattenPages", () => {
  it("joins pages and handles no data", () => {
    expect(flattenPages({ pages: [{ items: [1, 2] }, { items: [3] }] })).toEqual([1, 2, 3]);
    expect(flattenPages(undefined)).toEqual([]);
  });
});
