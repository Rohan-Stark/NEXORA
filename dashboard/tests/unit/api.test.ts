import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import {
  ApiError,
  createTask,
  getClusterSummary,
  getExplanation,
  getHealth,
  getNode,
  getSchedulerMetrics,
  getSchedulerStatus,
  getTask,
  getTaskLogs,
  listNodes,
  listPlacements,
  listTasks,
  toApiError,
} from "@/services/api";
import { BASE, errorBody, page } from "../handlers";
import { makeNode, makeSummary, makeTaskDetail } from "../fixtures";
import { server } from "../server";

describe("api service", () => {
  it("returns parsed, typed data", async () => {
    const summary = await getClusterSummary({ windowHours: 6, bucketMinutes: 30, recent: 5 });
    expect(summary.nodes.total).toBe(3);
    expect((await getNode("abc", 15)).hostname).toBe("worker-1");
    expect((await getTask("abc")).name).toBe("build-image");
    expect((await getSchedulerStatus()).strategy).toBe("spread");
    expect((await getSchedulerMetrics()).scheduler_success_total).toBe(4);
    expect((await getExplanation("abc")).selected_hostname).toBe("worker-1");
    expect((await getTaskLogs("abc", { attempt: 1, afterSeq: -1, limit: 10 })).entries).toHaveLength(2);
    expect((await listNodes()).items).toHaveLength(2);
    expect((await listTasks()).items).toHaveLength(2);
    expect((await listPlacements()).items).toHaveLength(2);
  });

  it("sends filters as repeated query parameters and drops empty ones", async () => {
    let seen: URLSearchParams | undefined;
    server.use(
      http.get(`${BASE}/tasks`, ({ request }) => {
        seen = new URL(request.url).searchParams;
        return HttpResponse.json(page([]));
      }),
    );
    await listTasks({ status: ["failed", "queued"], name: "", nodeId: undefined }, "cursor-1", 25);
    expect(seen?.getAll("status")).toEqual(["failed", "queued"]);
    expect(seen?.get("cursor")).toBe("cursor-1");
    expect(seen?.get("limit")).toBe("25");
    expect(seen?.has("name")).toBe(false);
    expect(seen?.has("node_id")).toBe(false);
  });

  it("maps node and placement filters onto the API's parameter names", async () => {
    const seen: URLSearchParams[] = [];
    server.use(
      http.get(`${BASE}/nodes`, ({ request }) => {
        seen.push(new URL(request.url).searchParams);
        return HttpResponse.json(page([makeNode()]));
      }),
      http.get(`${BASE}/scheduler/history`, ({ request }) => {
        seen.push(new URL(request.url).searchParams);
        return HttpResponse.json(page([]));
      }),
    );
    await listNodes({ status: ["online"], osType: "macos", gpuPresent: false });
    await listPlacements({ outcome: "unschedulable", nodeId: "n1", taskId: "t1" });
    expect(seen[0]?.get("os_type")).toBe("macos");
    expect(seen[0]?.get("gpu_present")).toBe("false");
    expect(seen[1]?.get("outcome")).toBe("unschedulable");
    expect(seen[1]?.get("node_id")).toBe("n1");
    expect(seen[1]?.get("task_id")).toBe("t1");
  });

  it("sends the cluster summary window", async () => {
    let seen: URLSearchParams | undefined;
    server.use(
      http.get(`${BASE}/cluster/summary`, ({ request }) => {
        seen = new URL(request.url).searchParams;
        return HttpResponse.json(makeSummary());
      }),
    );
    await getClusterSummary({ windowHours: 6, bucketMinutes: 30, recent: 5 });
    expect(Object.fromEntries(seen ?? [])).toEqual({ window_hours: "6", bucket_minutes: "30", recent: "5" });
  });

  it("submits a task with an idempotency key", async () => {
    let key: string | null = null;
    let body: unknown;
    server.use(
      http.post(`${BASE}/tasks`, async ({ request }) => {
        key = request.headers.get("idempotency-key");
        body = await request.json();
        return HttpResponse.json(makeTaskDetail({ name: "created" }), { status: 201 });
      }),
    );
    const submission = {
      name: "created",
      image: "python:3.12-alpine",
      command: null,
      environment: {},
      required_resources: { cpu_cores: 1, memory_mib: 256, gpu: false, gpu_model: null, os_type: null },
      timeout_seconds: 60,
      max_attempts: 1,
      priority: 3,
    };
    const created = await createTask(submission, "key-123");
    expect(created.name).toBe("created");
    expect(key).toBe("key-123");
    expect(body).toEqual(submission);
  });

  it("turns the coordinator's error envelope into an ApiError", async () => {
    server.use(http.get(`${BASE}/tasks/:id`, () => errorBody("TASK_NOT_FOUND", "Task not found", 404)));
    const error = await getTask("missing").catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    const api = error as ApiError;
    expect(api.status).toBe(404);
    expect(api.code).toBe("TASK_NOT_FOUND");
    expect(api.message).toBe("Task not found");
    expect(api.correlationId).toBe("corr-1");
    expect(api.isRetryable).toBe(false);
  });

  it("marks 5xx errors as retryable", async () => {
    server.use(http.get(`${BASE}/nodes`, () => errorBody("INTERNAL", "boom", 500)));
    const error = (await listNodes().catch((caught: unknown) => caught)) as ApiError;
    expect(error.status).toBe(500);
    expect(error.isRetryable).toBe(true);
  });

  it("copes with an error body that is not the envelope", async () => {
    server.use(http.get(`${BASE}/nodes`, () => new HttpResponse("<html>bad gateway</html>", { status: 502 })));
    const error = (await listNodes().catch((caught: unknown) => caught)) as ApiError;
    expect(error.code).toBe("HTTP_ERROR");
    expect(error.status).toBe(502);
  });

  it("flags a response that breaks the contract", async () => {
    server.use(http.get(`${BASE}/scheduler/status`, () => HttpResponse.json({ enabled: "yes" })));
    const error = (await getSchedulerStatus().catch((caught: unknown) => caught)) as ApiError;
    expect(error.code).toBe("CONTRACT_MISMATCH");
    expect(Array.isArray(error.details)).toBe(true);
  });

  it("reports a network failure", async () => {
    server.use(http.get(`${BASE}/nodes`, () => HttpResponse.error()));
    const error = (await listNodes().catch((caught: unknown) => caught)) as ApiError;
    expect(error.code).toBe("NETWORK_ERROR");
    expect(error.status).toBeNull();
    expect(error.isRetryable).toBe(true);
  });

  it("treats a 503 health response as data", async () => {
    server.use(
      http.get(`${BASE}/health`, () =>
        HttpResponse.json({ status: "unavailable", version: "0.1.0", time: "2026-01-15T12:00:00.000Z", checks: { postgres: "error", redis: "ok" } }, { status: 503 }),
      ),
    );
    const health = await getHealth();
    expect(health.status).toBe("unavailable");
    expect(health.checks?.postgres).toBe("error");
  });
});

describe("toApiError", () => {
  it("passes ApiError through and wraps anything else", () => {
    const original = new ApiError("x", { code: "C" });
    expect(toApiError(original)).toBe(original);
    expect(toApiError(new Error("plain")).message).toBe("plain");
    expect(toApiError("weird").code).toBe("UNKNOWN");
  });
});
