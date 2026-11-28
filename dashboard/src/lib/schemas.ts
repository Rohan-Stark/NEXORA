import { z } from "zod";

/**
 * Zod schemas mirroring the coordinator API (see coordinator/schemas/*.py).
 * Every response is parsed with these, so a contract drift surfaces as an explicit error
 * in the UI instead of silently wrong data. Types are derived with z.infer.
 */

export const nodeStatus = z.enum(["online", "busy", "offline"]);
export const osType = z.enum(["windows", "linux", "macos"]);
export const taskStatus = z.enum(["created", "queued", "assigned", "running", "success", "failed"]);
export const terminationReason = z.enum([
  "exited",
  "oom_killed",
  "timeout",
  "image_pull_failed",
  "start_failed",
  "lost",
]);
export const logLevel = z.enum(["debug", "info", "warning", "error"]);
export const logStream = z.enum(["stdout", "stderr", "system"]);
export const placementOutcome = z.enum(["placed", "unschedulable"]);

export type NodeStatus = z.infer<typeof nodeStatus>;
export type OsType = z.infer<typeof osType>;
export type TaskStatus = z.infer<typeof taskStatus>;
export type LogLevel = z.infer<typeof logLevel>;
export type LogStream = z.infer<typeof logStream>;
export type PlacementOutcome = z.infer<typeof placementOutcome>;

export const NODE_STATUSES = nodeStatus.options;
export const TASK_STATUSES = taskStatus.options;
export const OS_TYPES = osType.options;
export const LOG_LEVELS = logLevel.options;
export const LOG_STREAMS = logStream.options;

const timestamp = z.string();

export function pageOf<T extends z.ZodTypeAny>(item: T) {
  return z.object({ items: z.array(item), next_cursor: z.string().nullable() });
}

export const metricsSample = z.object({
  cpu_usage_percent: z.number(),
  ram_usage_percent: z.number(),
  gpu_usage_percent: z.number().nullable(),
  disk_usage_percent: z.number(),
  recorded_at: timestamp,
});
export type MetricsSample = z.infer<typeof metricsSample>;

export const nodeAllocation = z.object({
  reserved_cpu_cores: z.number(),
  reserved_memory_mib: z.number(),
  gpu_reserved: z.boolean(),
  active_tasks: z.number(),
});

export const nodeSummary = z.object({
  id: z.string(),
  hostname: z.string(),
  ip_address: z.string(),
  os_type: osType,
  cpu_cores: z.number(),
  ram_total_mib: z.number(),
  gpu_present: z.boolean(),
  gpu_model: z.string().nullable(),
  status: nodeStatus,
  registered_at: timestamp,
  last_seen_at: timestamp,
  latest_metrics: metricsSample.nullable(),
  allocation: nodeAllocation,
});
export type NodeSummary = z.infer<typeof nodeSummary>;

export const nodeDetail = nodeSummary.extend({
  arch: z.string(),
  os_version: z.string().nullable(),
  agent_version: z.string(),
  docker_available: z.boolean(),
  status_changed_at: timestamp,
  metrics_history: z.array(metricsSample),
  active_task_ids: z.array(z.string()),
});
export type NodeDetail = z.infer<typeof nodeDetail>;

export const nodePage = pageOf(nodeSummary);

export const requiredResources = z.object({
  cpu_cores: z.number(),
  memory_mib: z.number(),
  gpu: z.boolean(),
  gpu_model: z.string().nullable(),
  os_type: osType.nullable(),
});
export type RequiredResources = z.infer<typeof requiredResources>;

export const taskSummary = z.object({
  id: z.string(),
  name: z.string(),
  status: taskStatus,
  status_reason: z.string().nullable(),
  assigned_node_id: z.string().nullable(),
  priority: z.number(),
  created_at: timestamp,
  started_at: timestamp.nullable(),
  completed_at: timestamp.nullable(),
});
export type TaskSummary = z.infer<typeof taskSummary>;
export const taskPage = pageOf(taskSummary);

export const placementCandidate = z.object({
  node_id: z.string(),
  hostname: z.string(),
  accepted: z.boolean(),
  score: z.number().nullable(),
  rejections: z.array(z.string()),
});

export const taskPlacement = z.object({
  outcome: z.string(),
  node_id: z.string().nullable(),
  score: z.number().nullable(),
  strategy: z.string(),
  candidates: z.array(placementCandidate),
  summary: z.string(),
});

export const executionResult = z.object({
  id: z.string(),
  node_id: z.string(),
  attempt: z.number(),
  termination_reason: terminationReason,
  exit_code: z.number().nullable(),
  success: z.boolean(),
  duration_seconds: z.number().nullable(),
  error_message: z.string().nullable(),
  output_location: z.string(),
  failure_category: z.string().nullable().optional(),
  retryable: z.boolean().nullable().optional(),
  recovery: z.string().nullable().optional(),
  output_bytes: z.number().nullable().optional(),
  container: z.record(z.unknown()).nullable().optional(),
  placement_id: z.string().nullable().optional(),
});
export type ExecutionResult = z.infer<typeof executionResult>;

export const taskEvent = z.object({
  from_status: taskStatus.nullable(),
  to_status: taskStatus,
  attempt: z.number(),
  node_id: z.string().nullable(),
  reason: z.string().nullable(),
  occurred_at: timestamp,
});
export type TaskEvent = z.infer<typeof taskEvent>;

export const taskDetail = taskSummary.extend({
  task_type: z.string(),
  image: z.string(),
  command: z.array(z.string()).nullable(),
  environment: z.record(z.string()),
  required_resources: requiredResources,
  timeout_seconds: z.number(),
  max_attempts: z.number(),
  attempt: z.number(),
  run_count: z.number(),
  placement: taskPlacement.nullable(),
  result: executionResult.nullable(),
  log_truncated: z.boolean(),
  events: z.array(taskEvent),
});
export type TaskDetail = z.infer<typeof taskDetail>;

export const logEntry = z.object({
  seq: z.number(),
  level: logLevel,
  stream: logStream,
  message: z.string(),
  timestamp,
});
export type LogEntry = z.infer<typeof logEntry>;

export const logPage = z.object({
  task_id: z.string(),
  attempt: z.number(),
  entries: z.array(logEntry),
  next_after_seq: z.number(),
  truncated: z.boolean(),
  complete: z.boolean(),
});
export type LogPage = z.infer<typeof logPage>;

export const healthResponse = z.object({
  status: z.enum(["ok", "degraded", "unavailable"]),
  version: z.string(),
  time: timestamp,
  checks: z.object({ postgres: z.enum(["ok", "error"]), redis: z.enum(["ok", "error"]) }).optional(),
});
export type HealthResponse = z.infer<typeof healthResponse>;

const capacity = z.object({
  total: z.number(),
  online: z.number(),
  reserved: z.number(),
  available: z.number(),
});
export type Capacity = z.infer<typeof capacity>;

export const nodeBrief = z.object({
  id: z.string(),
  hostname: z.string(),
  os_type: osType,
  status: nodeStatus,
  registered_at: timestamp,
  last_seen_at: timestamp,
  status_changed_at: timestamp,
});
export type NodeBrief = z.infer<typeof nodeBrief>;

export const finishedTask = z.object({
  id: z.string(),
  name: z.string(),
  status: taskStatus,
  status_reason: z.string().nullable(),
  node_id: z.string().nullable(),
  node_hostname: z.string().nullable(),
  started_at: timestamp.nullable(),
  completed_at: timestamp,
  duration_seconds: z.number().nullable(),
});
export type FinishedTask = z.infer<typeof finishedTask>;

export const placementBrief = z.object({
  id: z.string(),
  task_id: z.string(),
  task_name: z.string(),
  node_id: z.string().nullable(),
  node_hostname: z.string().nullable(),
  outcome: placementOutcome,
  score: z.number().nullable(),
  reason: z.string(),
  decided_at: timestamp,
});
export type PlacementBrief = z.infer<typeof placementBrief>;

export const activityBucket = z.object({
  start: timestamp,
  created: z.number(),
  succeeded: z.number(),
  failed: z.number(),
  placed: z.number(),
  unschedulable: z.number(),
});
export type ActivityBucket = z.infer<typeof activityBucket>;

export const clusterSummary = z.object({
  generated_at: timestamp,
  window_hours: z.number(),
  bucket_minutes: z.number(),
  nodes: z.object({
    total: z.number(),
    online: z.number(),
    busy: z.number(),
    offline: z.number(),
    gpu: z.number(),
    stale: z.number(),
  }),
  tasks: z.object({
    total: z.number(),
    created: z.number(),
    queued: z.number(),
    assigned: z.number(),
    running: z.number(),
    success: z.number(),
    failed: z.number(),
  }),
  resources: z.object({
    cpu_cores: capacity,
    memory_mib: capacity,
    gpu_nodes: z.object({ total: z.number(), online: z.number(), reserved: z.number() }),
  }),
  liveness: z.object({
    heartbeat_interval_seconds: z.number(),
    offline_after_seconds: z.number(),
    stale_after_seconds: z.number(),
  }),
  activity: z.array(activityBucket),
  unresponsive_nodes: z.array(nodeBrief),
  stale_nodes: z.array(nodeBrief),
  recovered_nodes: z.array(nodeBrief),
  recent: z.object({
    registrations: z.array(nodeBrief),
    executions: z.array(finishedTask),
    failures: z.array(finishedTask),
    placements: z.array(placementBrief),
  }),
});
export type ClusterSummary = z.infer<typeof clusterSummary>;

export const schedulerStatus = z.object({
  enabled: z.boolean(),
  loop_running: z.boolean(),
  version: z.string(),
  strategy: z.string(),
  interval_seconds: z.number(),
  failover_enabled: z.boolean(),
  require_container_runtime: z.boolean(),
  weights: z.record(z.number()),
  last_cycle_at: timestamp.nullable(),
  last_cycle: z
    .object({
      considered: z.number(),
      placed: z.number(),
      unschedulable: z.number(),
      conflicts: z.number(),
      failovers: z.number(),
      skipped: z.boolean(),
      duration_seconds: z.number(),
    })
    .nullable(),
});
export type SchedulerStatus = z.infer<typeof schedulerStatus>;

export const schedulerMetrics = z.object({
  scheduler_requests_total: z.object({ total: z.number(), by_operation: z.record(z.number()) }),
  scheduler_success_total: z.number(),
  scheduler_failure_total: z.number(),
  node_filter_count: z.object({
    total: z.number(),
    by_code: z.record(z.number()),
    by_filter: z.record(z.number()),
  }),
  placement_duration: z.object({
    count: z.number(),
    sum_seconds: z.number(),
    avg_seconds: z.number(),
    max_seconds: z.number(),
    p50_seconds: z.number(),
    p95_seconds: z.number(),
  }),
  reschedule_count: z.number(),
  candidate_count: z.object({
    observations: z.number(),
    total: z.number(),
    last: z.number(),
    avg: z.number(),
  }),
});
export type SchedulerMetrics = z.infer<typeof schedulerMetrics>;

export const placementHistoryItem = z.object({
  id: z.string(),
  task_id: z.string(),
  task_name: z.string().nullable(),
  node_id: z.string().nullable(),
  node_hostname: z.string().nullable(),
  attempt: z.number(),
  outcome: z.string(),
  trigger: z.string(),
  score: z.number().nullable(),
  strategy: z.string(),
  reason: z.string(),
  candidate_count: z.number(),
  scheduler_version: z.string(),
  decided_at: timestamp,
});
export type PlacementHistoryItem = z.infer<typeof placementHistoryItem>;
export const placementHistoryPage = pageOf(placementHistoryItem);

const filterDecision = z.object({
  name: z.string(),
  passed: z.boolean(),
  codes: z.array(z.string()),
  detail: z.string(),
});
const scoreComponent = z.object({
  name: z.string(),
  value: z.number(),
  weight: z.number(),
  weighted: z.number(),
  detail: z.string(),
});
export const explanationCandidate = z.object({
  node_id: z.string(),
  hostname: z.string(),
  accepted: z.boolean(),
  score: z.number().nullable(),
  rejections: z.array(z.string()),
  filters: z.array(filterDecision),
  components: z.array(scoreComponent),
});
export type ExplanationCandidate = z.infer<typeof explanationCandidate>;

export const placementExplanation = z.object({
  task_id: z.string(),
  decision_id: z.string(),
  attempt: z.number(),
  outcome: z.string(),
  trigger: z.string(),
  selected_node_id: z.string().nullable(),
  selected_hostname: z.string().nullable(),
  score: z.number().nullable(),
  strategy: z.string(),
  reason: z.string(),
  scheduler_version: z.string(),
  decided_at: timestamp,
  explanation: z.object({
    summary: z.string(),
    reasons: z.array(z.string()),
    weights: z.record(z.number()),
    evaluated: z.number(),
    feasible: z.number(),
    candidates: z.array(explanationCandidate),
    truncated: z.boolean(),
  }),
});
export type PlacementExplanation = z.infer<typeof placementExplanation>;

export const errorEnvelope = z.object({
  error: z.object({
    code: z.string(),
    message: z.string(),
    details: z.unknown().optional(),
    correlation_id: z.string().optional(),
  }),
});

/** Task submission form (browser-side validation mirrors TaskCreateRequest). */
export const taskFormSchema = z
  .object({
    name: z.string().trim().min(1, "Name is required").max(128, "At most 128 characters"),
    image: z
      .string()
      .trim()
      .min(1, "Image is required")
      .max(255, "At most 255 characters")
      .regex(/^[^\s]+$/, "An image reference cannot contain whitespace"),
    command: z.string(),
    environment: z.string(),
    cpu_cores: z.coerce.number({ invalid_type_error: "Enter a number" }).gt(0, "Must be greater than 0").max(4096),
    memory_mib: z.coerce.number({ invalid_type_error: "Enter a number" }).int("Whole MiB only").min(16, "At least 16 MiB").max(16_777_216),
    gpu: z.boolean(),
    gpu_model: z.string().trim(),
    os_type: z.enum(["any", ...osType.options]),
    timeout_seconds: z.coerce.number({ invalid_type_error: "Enter a number" }).int().min(1).max(86_400),
    max_attempts: z.coerce.number({ invalid_type_error: "Enter a number" }).int().min(1).max(5),
    priority: z.coerce.number({ invalid_type_error: "Enter a number" }).int().min(0).max(100),
  })
  .superRefine((value, context) => {
    if (value.gpu_model && !value.gpu) {
      context.addIssue({ code: "custom", path: ["gpu_model"], message: "Only allowed when GPU is required" });
    }
    for (const line of value.environment.split("\n").map((l) => l.trim()).filter(Boolean)) {
      const separator = line.indexOf("=");
      const key = separator > 0 ? line.slice(0, separator) : "";
      if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(key)) {
        context.addIssue({ code: "custom", path: ["environment"], message: `Use KEY=value per line (invalid: ${line.slice(0, 32)})` });
        break;
      }
      if (key.startsWith("NEXORA_")) {
        context.addIssue({ code: "custom", path: ["environment"], message: "Names starting with NEXORA_ are reserved" });
        break;
      }
    }
  });
export type TaskFormInput = z.input<typeof taskFormSchema>;
export type TaskFormValues = z.output<typeof taskFormSchema>;
