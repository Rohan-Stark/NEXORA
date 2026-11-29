import { HttpResponse, http } from "msw";

import {
  iso,
  makeBrief,
  makeExplanation,
  makeLog,
  makeMetrics,
  makeNode,
  makeNodeDetail,
  makePlacement,
  makeStatus,
  makeSummary,
  makeTask,
  makeTaskDetail,
} from "./fixtures";

export const BASE = "http://localhost:3000/api/coordinator";

export const page = <T,>(items: T[], next: string | null = null) => ({ items, next_cursor: next });

export const NODES = [
  makeNode(),
  makeNode({ id: "44444444-4444-4444-8444-444444444444", hostname: "gpu-box", gpu_present: true, gpu_model: "L4", status: "busy" }),
];
export const TASKS = [
  makeTask(),
  makeTask({ id: "88888888-8888-4888-8888-888888888888", name: "nightly-report", status: "success", completed_at: iso(-60), priority: 0 }),
];

/** Healthy-cluster defaults; individual tests override what they care about with server.use(). */
export const defaultHandlers = [
  http.get(`${BASE}/health`, () => HttpResponse.json({ status: "ok", version: "0.1.0", time: iso(), checks: { postgres: "ok", redis: "ok" } })),
  http.get(`${BASE}/cluster/summary`, () => HttpResponse.json(makeSummary())),
  http.get(`${BASE}/nodes`, () => HttpResponse.json(page(NODES))),
  http.get(`${BASE}/nodes/:id`, ({ params }) => HttpResponse.json(makeNodeDetail({ id: String(params.id) }))),
  http.get(`${BASE}/tasks`, () => HttpResponse.json(page(TASKS))),
  http.get(`${BASE}/tasks/:id`, ({ params }) => HttpResponse.json(makeTaskDetail({ id: String(params.id) }))),
  http.get(`${BASE}/tasks/:id/logs`, ({ params }) =>
    HttpResponse.json({ task_id: params.id, attempt: 1, entries: [makeLog(0), makeLog(1, { level: "error", stream: "stderr", message: "boom" })], next_after_seq: 1, truncated: false, complete: true }),
  ),
  http.get(`${BASE}/scheduler/status`, () => HttpResponse.json(makeStatus())),
  http.get(`${BASE}/scheduler/metrics`, () => HttpResponse.json(makeMetrics())),
  http.get(`${BASE}/scheduler/history`, () => HttpResponse.json(page([makePlacement(), makePlacement({ id: "99999999-9999-4999-8999-999999999999", outcome: "unschedulable", node_id: null, node_hostname: null, score: null, task_name: "nightly-report", reason: "no feasible node" })]))),
  http.get(`${BASE}/scheduler/explanations/:taskId`, () => HttpResponse.json(makeExplanation())),
];

export const errorBody = (code: string, message: string, status = 500) =>
  HttpResponse.json({ error: { code, message, details: [], correlation_id: "corr-1" } }, { status });

export { makeBrief };
