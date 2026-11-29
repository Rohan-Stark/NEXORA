import { describe, expect, it } from "vitest";

import { clusterSummary, nodePage, schedulerStatus, taskDetail, taskFormSchema } from "@/lib/schemas";
import { makeNode, makeStatus, makeSummary, makeTaskDetail } from "../fixtures";

const valid = {
  name: "build",
  image: "python:3.12-alpine",
  command: "",
  environment: "",
  cpu_cores: "1",
  memory_mib: "512",
  gpu: false,
  gpu_model: "",
  os_type: "any" as const,
  timeout_seconds: "60",
  max_attempts: "1",
  priority: "0",
};

describe("response schemas", () => {
  it("accept the shapes the coordinator sends", () => {
    expect(clusterSummary.safeParse(makeSummary()).success).toBe(true);
    expect(taskDetail.safeParse(makeTaskDetail()).success).toBe(true);
    expect(nodePage.safeParse({ items: [makeNode()], next_cursor: null }).success).toBe(true);
    expect(schedulerStatus.safeParse(makeStatus()).success).toBe(true);
  });

  it("reject responses that drift from the contract", () => {
    expect(nodePage.safeParse({ items: [{ id: 1 }], next_cursor: null }).success).toBe(false);
    expect(taskDetail.safeParse({ ...makeTaskDetail(), status: "exploded" }).success).toBe(false);
    expect(clusterSummary.safeParse({}).success).toBe(false);
  });
});

describe("task form schema", () => {
  it("coerces numeric inputs", () => {
    const parsed = taskFormSchema.parse(valid);
    expect(parsed.cpu_cores).toBe(1);
    expect(parsed.memory_mib).toBe(512);
    expect(parsed.priority).toBe(0);
  });

  it("requires a name and an image", () => {
    const result = taskFormSchema.safeParse({ ...valid, name: " ", image: "" });
    expect(result.success).toBe(false);
    const messages = result.success ? [] : result.error.issues.map((issue) => issue.message);
    expect(messages).toContain("Name is required");
    expect(messages).toContain("Image is required");
  });

  it.each([
    [{ image: "bad image" }, "An image reference cannot contain whitespace"],
    [{ cpu_cores: "0" }, "Must be greater than 0"],
    [{ cpu_cores: "abc" }, "Enter a number"],
    [{ memory_mib: "8" }, "At least 16 MiB"],
    [{ memory_mib: "20.5" }, "Whole MiB only"],
    [{ priority: "101" }, undefined],
    [{ max_attempts: "6" }, undefined],
    [{ timeout_seconds: "0" }, undefined],
    [{ gpu_model: "L4" }, "Only allowed when GPU is required"],
    [{ environment: "NO_EQUALS" }, undefined],
    [{ environment: "NEXORA_TOKEN=1" }, "Names starting with NEXORA_ are reserved"],
    [{ environment: "1BAD=1" }, undefined],
  ])("rejects %j", (override, message) => {
    const result = taskFormSchema.safeParse({ ...valid, ...override });
    expect(result.success).toBe(false);
    if (message && !result.success) expect(result.error.issues.map((issue) => issue.message)).toContain(message);
  });

  it("accepts a GPU model together with a GPU", () => {
    expect(taskFormSchema.safeParse({ ...valid, gpu: true, gpu_model: "L4", environment: "A=1\nB=two" }).success).toBe(true);
  });
});
