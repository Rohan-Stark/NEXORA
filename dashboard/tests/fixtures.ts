/** Builders for coordinator API payloads. They describe the contract's shape; tests choose the values. */
import type {
  ActivityBucket,
  ClusterSummary,
  ExecutionResult,
  LogEntry,
  NodeBrief,
  NodeDetail,
  NodeSummary,
  PlacementExplanation,
  PlacementHistoryItem,
  SchedulerMetrics,
  SchedulerStatus,
  TaskDetail,
  TaskSummary,
} from "@/lib/schemas";

const NOW = Date.parse("2026-01-15T12:00:00.000Z");
export const iso = (offsetSeconds = 0) => new Date(NOW + offsetSeconds * 1000).toISOString();

export function makeNode(overrides: Partial<NodeSummary> = {}): NodeSummary {
  return {
    id: "11111111-1111-4111-8111-111111111111",
    hostname: "worker-1",
    ip_address: "10.0.0.1",
    os_type: "linux",
    cpu_cores: 8,
    ram_total_mib: 16384,
    gpu_present: false,
    gpu_model: null,
    status: "online",
    registered_at: iso(-3600),
    last_seen_at: iso(-3),
    latest_metrics: { cpu_usage_percent: 35, ram_usage_percent: 60, gpu_usage_percent: null, disk_usage_percent: 40, recorded_at: iso(-3) },
    allocation: { reserved_cpu_cores: 2, reserved_memory_mib: 2048, gpu_reserved: false, active_tasks: 1 },
    ...overrides,
  };
}

export function makeNodeDetail(overrides: Partial<NodeDetail> = {}): NodeDetail {
  return {
    ...makeNode(),
    arch: "x86_64",
    os_version: "Ubuntu 24.04",
    agent_version: "0.1.0",
    docker_available: true,
    status_changed_at: iso(-3000),
    metrics_history: [
      { cpu_usage_percent: 30, ram_usage_percent: 55, gpu_usage_percent: null, disk_usage_percent: 40, recorded_at: iso(-120) },
      { cpu_usage_percent: 35, ram_usage_percent: 60, gpu_usage_percent: null, disk_usage_percent: 40, recorded_at: iso(-60) },
    ],
    active_task_ids: [],
    ...overrides,
  };
}

export function makeTask(overrides: Partial<TaskSummary> = {}): TaskSummary {
  return {
    id: "22222222-2222-4222-8222-222222222222",
    name: "build-image",
    status: "running",
    status_reason: null,
    assigned_node_id: "11111111-1111-4111-8111-111111111111",
    priority: 5,
    created_at: iso(-600),
    started_at: iso(-300),
    completed_at: null,
    ...overrides,
  };
}

export function makeResult(overrides: Partial<ExecutionResult> = {}): ExecutionResult {
  return {
    id: "33333333-3333-4333-8333-333333333333",
    node_id: "11111111-1111-4111-8111-111111111111",
    attempt: 1,
    termination_reason: "exited",
    exit_code: 0,
    success: true,
    duration_seconds: 12.5,
    error_message: null,
    output_location: "logs",
    failure_category: null,
    retryable: null,
    recovery: null,
    output_bytes: 2048,
    container: { image: "python:3.12-alpine", peak_memory_mib: 128, oom_killed: false },
    placement_id: null,
    ...overrides,
  };
}

export function makeTaskDetail(overrides: Partial<TaskDetail> = {}): TaskDetail {
  return {
    ...makeTask(),
    task_type: "container",
    image: "python:3.12-alpine",
    command: ["python", "-c", "print(1)"],
    environment: { GREETING: "hello" },
    required_resources: { cpu_cores: 2, memory_mib: 1024, gpu: false, gpu_model: null, os_type: null },
    timeout_seconds: 600,
    max_attempts: 2,
    attempt: 1,
    run_count: 1,
    placement: {
      outcome: "placed",
      node_id: "11111111-1111-4111-8111-111111111111",
      score: 71.5,
      strategy: "spread",
      summary: "placed on worker-1",
      candidates: [
        { node_id: "11111111-1111-4111-8111-111111111111", hostname: "worker-1", accepted: true, score: 71.5, rejections: [] },
        { node_id: "44444444-4444-4444-8444-444444444444", hostname: "worker-2", accepted: false, score: null, rejections: ["insufficient_cpu"] },
      ],
    },
    result: null,
    log_truncated: false,
    events: [
      { from_status: null, to_status: "queued", attempt: 0, node_id: null, reason: "submitted", occurred_at: iso(-600) },
      { from_status: "queued", to_status: "assigned", attempt: 1, node_id: "11111111-1111-4111-8111-111111111111", reason: "placed", occurred_at: iso(-590) },
    ],
    ...overrides,
  };
}

export function makeLog(seq: number, overrides: Partial<LogEntry> = {}): LogEntry {
  return { seq, level: "info", stream: "stdout", message: `line ${seq}`, timestamp: iso(-100 + seq), ...overrides };
}

export function makeBrief(overrides: Partial<NodeBrief> = {}): NodeBrief {
  return {
    id: "11111111-1111-4111-8111-111111111111",
    hostname: "worker-1",
    os_type: "linux",
    status: "online",
    registered_at: iso(-3600),
    last_seen_at: iso(-3),
    status_changed_at: iso(-3000),
    ...overrides,
  };
}

export function makeBuckets(count = 3): ActivityBucket[] {
  return Array.from({ length: count }, (_, index) => ({
    start: iso(-3600 * (count - index)),
    created: index + 1,
    succeeded: index,
    failed: index === 2 ? 1 : 0,
    placed: index + 1,
    unschedulable: index === 1 ? 2 : 0,
  }));
}

export function makeSummary(overrides: Partial<ClusterSummary> = {}): ClusterSummary {
  return {
    generated_at: iso(),
    window_hours: 24,
    bucket_minutes: 60,
    nodes: { total: 3, online: 2, busy: 0, offline: 1, gpu: 1, stale: 0 },
    tasks: { total: 10, created: 0, queued: 2, assigned: 1, running: 2, success: 4, failed: 1 },
    resources: {
      cpu_cores: { total: 24, online: 16, reserved: 4, available: 12 },
      memory_mib: { total: 49152, online: 32768, reserved: 4096, available: 28672 },
      gpu_nodes: { total: 1, online: 1, reserved: 0 },
    },
    liveness: { heartbeat_interval_seconds: 5, offline_after_seconds: 45, stale_after_seconds: 10 },
    activity: makeBuckets(),
    unresponsive_nodes: [makeBrief({ id: "55555555-5555-4555-8555-555555555555", hostname: "worker-lost", status: "offline" })],
    stale_nodes: [],
    recovered_nodes: [],
    recent: {
      registrations: [makeBrief()],
      executions: [
        {
          id: "22222222-2222-4222-8222-222222222222",
          name: "build-image",
          status: "success",
          status_reason: null,
          node_id: "11111111-1111-4111-8111-111111111111",
          node_hostname: "worker-1",
          started_at: iso(-300),
          completed_at: iso(-290),
          duration_seconds: 10,
        },
      ],
      failures: [
        {
          id: "66666666-6666-4666-8666-666666666666",
          name: "flaky-test",
          status: "failed",
          status_reason: "exited",
          node_id: null,
          node_hostname: null,
          started_at: null,
          completed_at: iso(-100),
          duration_seconds: null,
        },
      ],
      placements: [
        {
          id: "77777777-7777-4777-8777-777777777777",
          task_id: "22222222-2222-4222-8222-222222222222",
          task_name: "build-image",
          node_id: "11111111-1111-4111-8111-111111111111",
          node_hostname: "worker-1",
          outcome: "placed",
          score: 71.5,
          reason: "placed on worker-1",
          decided_at: iso(-590),
        },
      ],
    },
    ...overrides,
  };
}

export function makeStatus(overrides: Partial<SchedulerStatus> = {}): SchedulerStatus {
  return {
    enabled: true,
    loop_running: true,
    version: "1.0",
    strategy: "spread",
    interval_seconds: 2,
    failover_enabled: true,
    require_container_runtime: true,
    weights: { cpu: 0.3, ram: 0.3, gpu: 0.25, health: 0.1, failures: 0.05 },
    last_cycle_at: iso(-2),
    last_cycle: { considered: 3, placed: 2, unschedulable: 1, conflicts: 0, failovers: 0, skipped: false, duration_seconds: 0.021 },
    ...overrides,
  };
}

export function makeMetrics(overrides: Partial<SchedulerMetrics> = {}): SchedulerMetrics {
  return {
    scheduler_requests_total: { total: 5, by_operation: { schedule: 5 } },
    scheduler_success_total: 4,
    scheduler_failure_total: 1,
    node_filter_count: { total: 2, by_code: { insufficient_cpu: 2 }, by_filter: { cpu: 2 } },
    placement_duration: { count: 5, sum_seconds: 0.1, avg_seconds: 0.02, max_seconds: 0.05, p50_seconds: 0.02, p95_seconds: 0.04 },
    reschedule_count: 1,
    candidate_count: { observations: 5, total: 9, last: 2, avg: 1.8 },
    ...overrides,
  };
}

export function makePlacement(overrides: Partial<PlacementHistoryItem> = {}): PlacementHistoryItem {
  return {
    id: "77777777-7777-4777-8777-777777777777",
    task_id: "22222222-2222-4222-8222-222222222222",
    task_name: "build-image",
    node_id: "11111111-1111-4111-8111-111111111111",
    node_hostname: "worker-1",
    attempt: 1,
    outcome: "placed",
    trigger: "schedule",
    score: 71.5,
    strategy: "spread",
    reason: "placed on worker-1",
    candidate_count: 2,
    scheduler_version: "1.0",
    decided_at: iso(-590),
    ...overrides,
  };
}

export function makeExplanation(overrides: Partial<PlacementExplanation> = {}): PlacementExplanation {
  return {
    task_id: "22222222-2222-4222-8222-222222222222",
    decision_id: "77777777-7777-4777-8777-777777777777",
    attempt: 1,
    outcome: "placed",
    trigger: "schedule",
    selected_node_id: "11111111-1111-4111-8111-111111111111",
    selected_hostname: "worker-1",
    score: 71.5,
    strategy: "spread",
    reason: "placed on worker-1",
    scheduler_version: "1.0",
    decided_at: iso(-590),
    explanation: {
      summary: "worker-1 has the most headroom",
      reasons: ["lowest CPU load among feasible nodes"],
      weights: { cpu: 0.3 },
      evaluated: 2,
      feasible: 1,
      truncated: false,
      candidates: [
        {
          node_id: "11111111-1111-4111-8111-111111111111",
          hostname: "worker-1",
          accepted: true,
          score: 71.5,
          rejections: [],
          filters: [{ name: "cpu", passed: true, codes: [], detail: "8 cores free" }],
          components: [{ name: "cpu", value: 80, weight: 0.3, weighted: 24, detail: "35% used" }],
        },
        {
          node_id: "44444444-4444-4444-8444-444444444444",
          hostname: "worker-2",
          accepted: false,
          score: null,
          rejections: ["insufficient_cpu"],
          filters: [{ name: "cpu", passed: false, codes: ["insufficient_cpu"], detail: "needs 2, has 0.5" }],
          components: [],
        },
      ],
    },
    ...overrides,
  };
}
