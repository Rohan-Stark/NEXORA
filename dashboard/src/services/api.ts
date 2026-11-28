import axios, { AxiosError, type AxiosInstance, type AxiosRequestConfig } from "axios";
import { z } from "zod";

import { API_BASE_URL, PAGE_SIZE, REQUEST_TIMEOUT_MS } from "@/lib/config";
import {
  clusterSummary,
  errorEnvelope,
  healthResponse,
  logPage,
  nodeDetail,
  nodePage,
  placementExplanation,
  placementHistoryPage,
  schedulerMetrics,
  schedulerStatus,
  taskDetail,
  taskPage,
  type ClusterSummary,
  type HealthResponse,
  type LogPage,
  type NodeDetail,
  type NodeStatus,
  type OsType,
  type PlacementExplanation,
  type PlacementHistoryItem,
  type SchedulerMetrics,
  type SchedulerStatus,
  type TaskDetail,
  type TaskStatus,
  type TaskSummary,
  type NodeSummary,
} from "@/lib/schemas";

/** Every failure the UI can show, normalised from HTTP errors, network errors and contract drift. */
export class ApiError extends Error {
  readonly status: number | null;
  readonly code: string;
  readonly correlationId: string | null;
  readonly details: unknown;

  constructor(message: string, options: { status?: number | null; code: string; correlationId?: string | null; details?: unknown }) {
    super(message);
    this.name = "ApiError";
    this.status = options.status ?? null;
    this.code = options.code;
    this.correlationId = options.correlationId ?? null;
    this.details = options.details;
  }

  get isRetryable(): boolean {
    return this.status === null || this.status >= 500;
  }
}

export function toApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;
  if (axios.isAxiosError(error)) {
    const failure = error as AxiosError;
    if (failure.response) {
      const envelope = errorEnvelope.safeParse(failure.response.data);
      if (envelope.success) {
        const { code, message, details, correlation_id } = envelope.data.error;
        return new ApiError(message, { status: failure.response.status, code, correlationId: correlation_id ?? null, details });
      }
      return new ApiError(`The server answered with HTTP ${failure.response.status}.`, {
        status: failure.response.status,
        code: "HTTP_ERROR",
      });
    }
    if (failure.code === "ECONNABORTED") {
      return new ApiError("The request timed out.", { code: "TIMEOUT" });
    }
    return new ApiError("The dashboard server cannot be reached.", { code: "NETWORK_ERROR" });
  }
  return new ApiError(error instanceof Error ? error.message : "Unexpected error.", { code: "UNKNOWN" });
}

export const http: AxiosInstance = axios.create({
  baseURL: API_BASE_URL,
  timeout: REQUEST_TIMEOUT_MS,
  headers: { Accept: "application/json" },
  paramsSerializer: { indexes: null },
});

async function request<S extends z.ZodTypeAny>(schema: S, config: AxiosRequestConfig): Promise<z.infer<S>> {
  let response;
  try {
    response = await http.request(config);
  } catch (error) {
    throw toApiError(error);
  }
  const parsed = schema.safeParse(response.data);
  if (!parsed.success) {
    throw new ApiError("The coordinator answered with an unexpected response shape.", {
      status: response.status,
      code: "CONTRACT_MISMATCH",
      details: parsed.error.issues.slice(0, 5).map((issue) => `${issue.path.join(".")}: ${issue.message}`),
    });
  }
  return parsed.data;
}

type Params = Record<string, string | number | boolean | string[] | undefined>;

function clean(params: Params): Params {
  return Object.fromEntries(
    Object.entries(params).filter(([, value]) => value !== undefined && value !== "" && !(Array.isArray(value) && value.length === 0)),
  );
}

export interface ClusterSummaryParams {
  windowHours?: number;
  bucketMinutes?: number;
  recent?: number;
}

export function getClusterSummary(params: ClusterSummaryParams = {}): Promise<ClusterSummary> {
  return request(clusterSummary, {
    url: "/cluster/summary",
    params: clean({ window_hours: params.windowHours, bucket_minutes: params.bucketMinutes, recent: params.recent }),
  });
}

export async function getHealth(): Promise<HealthResponse> {
  // 503 carries a valid body that says which dependency is down; that is data, not a failure.
  return request(healthResponse, { url: "/health", validateStatus: (status) => status === 200 || status === 503 });
}

export interface NodeFilters {
  status?: NodeStatus[];
  osType?: OsType;
  gpuPresent?: boolean;
}

export function listNodes(filters: NodeFilters = {}, cursor?: string, limit = PAGE_SIZE) {
  return request(nodePage, {
    url: "/nodes",
    params: clean({ status: filters.status, os_type: filters.osType, gpu_present: filters.gpuPresent, limit, cursor }),
  });
}

export function getNode(id: string, historyMinutes = 60): Promise<NodeDetail> {
  return request(nodeDetail, { url: `/nodes/${encodeURIComponent(id)}`, params: { history_minutes: historyMinutes } });
}

export interface TaskFilters {
  status?: TaskStatus[];
  nodeId?: string;
  name?: string;
}

export function listTasks(filters: TaskFilters = {}, cursor?: string, limit = PAGE_SIZE) {
  return request(taskPage, {
    url: "/tasks",
    params: clean({ status: filters.status, node_id: filters.nodeId, name: filters.name, limit, cursor }),
  });
}

export function getTask(id: string): Promise<TaskDetail> {
  return request(taskDetail, { url: `/tasks/${encodeURIComponent(id)}` });
}

export interface TaskSubmission {
  name: string;
  image: string;
  command: string[] | null;
  environment: Record<string, string>;
  required_resources: {
    cpu_cores: number;
    memory_mib: number;
    gpu: boolean;
    gpu_model: string | null;
    os_type: OsType | null;
  };
  timeout_seconds: number;
  max_attempts: number;
  priority: number;
}

export function createTask(submission: TaskSubmission, idempotencyKey: string): Promise<TaskDetail> {
  return request(taskDetail, {
    method: "POST",
    url: "/tasks",
    data: submission,
    headers: { "Idempotency-Key": idempotencyKey, "Content-Type": "application/json" },
  });
}

export function getTaskLogs(id: string, params: { attempt?: number; afterSeq?: number; limit?: number } = {}): Promise<LogPage> {
  return request(logPage, {
    url: `/tasks/${encodeURIComponent(id)}/logs`,
    params: clean({ attempt: params.attempt, after_seq: params.afterSeq, limit: params.limit }),
  });
}

export function getSchedulerStatus(): Promise<SchedulerStatus> {
  return request(schedulerStatus, { url: "/scheduler/status" });
}

export function getSchedulerMetrics(): Promise<SchedulerMetrics> {
  return request(schedulerMetrics, { url: "/scheduler/metrics" });
}

export interface PlacementFilters {
  outcome?: "placed" | "unschedulable";
  nodeId?: string;
  taskId?: string;
}

export function listPlacements(filters: PlacementFilters = {}, cursor?: string, limit = PAGE_SIZE) {
  return request(placementHistoryPage, {
    url: "/scheduler/history",
    params: clean({ outcome: filters.outcome, node_id: filters.nodeId, task_id: filters.taskId, limit, cursor }),
  });
}

export function getExplanation(taskId: string): Promise<PlacementExplanation> {
  return request(placementExplanation, { url: `/scheduler/explanations/${encodeURIComponent(taskId)}` });
}

export type { NodeSummary, PlacementHistoryItem, SchedulerMetrics, TaskSummary };
