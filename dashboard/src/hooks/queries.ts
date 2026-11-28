"use client";

import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";

import { REFRESH_INTERVAL_MS } from "@/lib/config";
import type { LogEntry, LogPage } from "@/lib/schemas";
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
  type ClusterSummaryParams,
  type NodeFilters,
  type PlacementFilters,
  type TaskFilters,
  type TaskSubmission,
} from "@/services/api";

export const keys = {
  summary: (params: ClusterSummaryParams) => ["cluster", "summary", params] as const,
  health: ["health"] as const,
  nodes: (filters: NodeFilters) => ["nodes", filters] as const,
  node: (id: string, minutes: number) => ["node", id, minutes] as const,
  tasks: (filters: TaskFilters) => ["tasks", filters] as const,
  task: (id: string) => ["task", id] as const,
  logs: (id: string, attempt: number | undefined) => ["logs", id, attempt ?? "latest"] as const,
  schedulerStatus: ["scheduler", "status"] as const,
  schedulerMetrics: ["scheduler", "metrics"] as const,
  placements: (filters: PlacementFilters) => ["scheduler", "history", filters] as const,
  explanation: (taskId: string) => ["scheduler", "explanation", taskId] as const,
};

const live = { refetchInterval: REFRESH_INTERVAL_MS, placeholderData: keepPreviousData } as const;

export function useClusterSummary(params: ClusterSummaryParams = {}) {
  return useQuery({ queryKey: keys.summary(params), queryFn: () => getClusterSummary(params), ...live });
}

export function useHealth() {
  return useQuery({
    queryKey: keys.health,
    queryFn: async () => {
      const started = performance.now();
      const data = await getHealth();
      return { ...data, latencyMs: Math.round(performance.now() - started) };
    },
    ...live,
  });
}

export function flattenPages<T>(data: { pages: { items: T[] }[] } | undefined): T[] {
  return data ? data.pages.flatMap((page) => page.items) : [];
}

export function useNodes(filters: NodeFilters = {}) {
  return useInfiniteQuery({
    queryKey: keys.nodes(filters),
    queryFn: ({ pageParam }) => listNodes(filters, pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    ...live,
  });
}

export function useNode(id: string, historyMinutes = 60) {
  return useQuery({ queryKey: keys.node(id, historyMinutes), queryFn: () => getNode(id, historyMinutes), ...live });
}

export function useTasks(filters: TaskFilters = {}) {
  return useInfiniteQuery({
    queryKey: keys.tasks(filters),
    queryFn: ({ pageParam }) => listTasks(filters, pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    ...live,
  });
}

export function useTask(id: string) {
  return useQuery({ queryKey: keys.task(id), queryFn: () => getTask(id), ...live });
}

export function useSchedulerStatus() {
  return useQuery({ queryKey: keys.schedulerStatus, queryFn: getSchedulerStatus, ...live });
}

export function useSchedulerMetrics() {
  return useQuery({ queryKey: keys.schedulerMetrics, queryFn: getSchedulerMetrics, ...live });
}

export function usePlacements(filters: PlacementFilters = {}) {
  return useInfiniteQuery({
    queryKey: keys.placements(filters),
    queryFn: ({ pageParam }) => listPlacements(filters, pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    ...live,
  });
}

export function useExplanation(taskId: string | null) {
  return useQuery({
    queryKey: keys.explanation(taskId ?? ""),
    queryFn: () => getExplanation(taskId as string),
    enabled: taskId !== null,
    retry: false,
  });
}

export interface LogStreamData {
  taskId: string;
  attempt: number;
  entries: LogEntry[];
  nextAfterSeq: number;
  truncated: boolean;
  complete: boolean;
}

const LOG_PAGE_LIMIT = 1000;
const MAX_LOG_ENTRIES = 20_000;

/** Fetch only what is new since the previous poll and append it (entries are ordered by seq). */
export async function fetchLogIncrement(
  taskId: string,
  attempt: number | undefined,
  previous: LogStreamData | undefined,
  fetchPage: (afterSeq: number) => Promise<LogPage> = (afterSeq) => getTaskLogs(taskId, { attempt, afterSeq, limit: LOG_PAGE_LIMIT }),
): Promise<LogStreamData> {
  const keep = previous && (attempt === undefined || previous.attempt === attempt) ? previous : undefined;
  let entries = keep?.entries ?? [];
  let cursor = keep?.nextAfterSeq ?? -1;
  let last: LogPage | undefined;
  let currentAttempt = keep?.attempt;
  for (let guard = 0; guard < 50; guard += 1) {
    const page = await fetchPage(cursor);
    if (currentAttempt !== undefined && page.attempt !== currentAttempt) {
      // a newer attempt started: its sequence numbers restart, so read it from the beginning
      entries = [];
      cursor = -1;
      currentAttempt = page.attempt;
      continue;
    }
    currentAttempt = page.attempt;
    last = page;
    entries = entries.concat(page.entries);
    cursor = page.next_after_seq;
    if (page.entries.length < LOG_PAGE_LIMIT) break;
  }
  if (!last) throw new ApiError("No log page was returned.", { code: "EMPTY" });
  return {
    taskId,
    attempt: last.attempt,
    entries: entries.length > MAX_LOG_ENTRIES ? entries.slice(entries.length - MAX_LOG_ENTRIES) : entries,
    nextAfterSeq: cursor,
    truncated: last.truncated,
    complete: last.complete,
  };
}

export function useTaskLogs(taskId: string | null, attempt?: number) {
  const client = useQueryClient();
  return useQuery({
    queryKey: keys.logs(taskId ?? "", attempt),
    enabled: taskId !== null,
    queryFn: () => {
      const key = keys.logs(taskId as string, attempt);
      return fetchLogIncrement(taskId as string, attempt, client.getQueryData<LogStreamData>(key));
    },
    refetchInterval: (query) => (query.state.data?.complete ? false : REFRESH_INTERVAL_MS),
  });
}

export function useCreateTask() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ submission, idempotencyKey }: { submission: TaskSubmission; idempotencyKey: string }) =>
      createTask(submission, idempotencyKey),
    onSuccess: () => invalidateTaskViews(client),
  });
}

export function invalidateTaskViews(client: QueryClient): Promise<unknown> {
  return Promise.all([
    client.invalidateQueries({ queryKey: ["tasks"] }),
    client.invalidateQueries({ queryKey: ["cluster"] }),
  ]);
}
