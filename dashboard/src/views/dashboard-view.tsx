"use client";

import { useState } from "react";
import Link from "next/link";
import { AlertTriangle, Boxes, CheckCircle2, Clock, Cpu, MemoryStick, Server, XCircle } from "lucide-react";

import { CapacityChart, SchedulerActivityChart, StatusDistributionChart, TaskTrendChart, UtilizationChart, hasActivity } from "@/components/charts";
import { MetricCard } from "@/components/metric-card";
import { PageHeader } from "@/components/page-header";
import { PlacementTable } from "@/components/placement-table";
import { EmptyState, ErrorBoundary, QueryView } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { SummaryCard } from "@/components/summary-card";
import { Timestamp } from "@/components/timestamp";
import { Select } from "@/components/ui/input";
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { flattenPages, useClusterSummary, useNodes } from "@/hooks/queries";
import { formatCores, formatDuration, formatMiB, shortId } from "@/lib/format";
import type { ClusterSummary, FinishedTask, NodeBrief } from "@/lib/schemas";

/** Window choices and the bucket size that keeps each chart readable (about 12 to 28 points). */
export const WINDOWS = [
  { label: "Last hour", hours: 1, bucketMinutes: 5 },
  { label: "Last 6 hours", hours: 6, bucketMinutes: 30 },
  { label: "Last 24 hours", hours: 24, bucketMinutes: 60 },
  { label: "Last 7 days", hours: 168, bucketMinutes: 360 },
] as const;

export function NodeBriefList({ title, nodes, empty }: { title: string; nodes: NodeBrief[]; empty: string }) {
  return (
    <MetricCard title={title}>
      {nodes.length === 0 ? (
        <p className="text-sm text-muted-foreground">{empty}</p>
      ) : (
        <ul className="space-y-2">
          {nodes.map((node) => (
            <li key={node.id} className="flex items-center justify-between gap-2 text-sm">
              <Link href={`/nodes/${node.id}`} className="font-medium hover:underline">
                {node.hostname}
              </Link>
              <span className="flex items-center gap-2 text-xs text-muted-foreground">
                <StatusBadge kind="node" status={node.status} />
                <Timestamp value={node.last_seen_at} />
              </span>
            </li>
          ))}
        </ul>
      )}
    </MetricCard>
  );
}

export function FinishedTaskTable({ title, tasks, empty }: { title: string; tasks: FinishedTask[]; empty: string }) {
  return (
    <MetricCard title={title}>
      {tasks.length === 0 ? (
        <p className="text-sm text-muted-foreground">{empty}</p>
      ) : (
        <Table>
          <TableCaption>{title}</TableCaption>
          <TableHeader>
            <TableRow>
              <TableHead>Task</TableHead>
              <TableHead>Result</TableHead>
              <TableHead>Node</TableHead>
              <TableHead>Took</TableHead>
              <TableHead>Finished</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {tasks.map((task) => (
              <TableRow key={task.id}>
                <TableCell>
                  <Link href={`/tasks/${task.id}`} className="font-medium hover:underline">
                    {task.name}
                  </Link>
                </TableCell>
                <TableCell>
                  <StatusBadge kind="task" status={task.status} />
                </TableCell>
                <TableCell>{task.node_hostname ?? (task.node_id ? shortId(task.node_id) : "-")}</TableCell>
                <TableCell className="tabular-nums">{formatDuration(task.duration_seconds)}</TableCell>
                <TableCell>
                  <Timestamp value={task.completed_at} />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </MetricCard>
  );
}

function Overview({ summary }: { summary: ClusterSummary }) {
  const { nodes, tasks, resources } = summary;
  const noNodes = nodes.total === 0;
  return (
    <>
      <section aria-label="Cluster summary" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <SummaryCard
          title="Nodes online"
          value={`${nodes.online + nodes.busy} / ${nodes.total}`}
          hint={`${nodes.busy} busy · ${nodes.gpu} with GPU`}
          icon={Server}
          href="/nodes"
          tone={noNodes ? "warning" : "success"}
        />
        <SummaryCard
          title="Offline or stale"
          value={nodes.offline + nodes.stale}
          hint={`${nodes.offline} offline · ${nodes.stale} silent for ${summary.liveness.stale_after_seconds}s+`}
          icon={AlertTriangle}
          href="/health"
          tone={nodes.offline + nodes.stale > 0 ? "danger" : "neutral"}
        />
        <SummaryCard title="Running" value={tasks.running + tasks.assigned} hint={`${tasks.assigned} assigned, ${tasks.running} running`} icon={Boxes} href="/tasks" tone="info" />
        <SummaryCard title="Queued" value={tasks.queued + tasks.created} hint="waiting for a node" icon={Clock} href="/tasks" tone={tasks.queued > 0 ? "warning" : "neutral"} />
        <SummaryCard title="Succeeded" value={tasks.success} hint={`of ${tasks.total} tasks`} icon={CheckCircle2} href="/tasks" tone="success" />
        <SummaryCard title="Failed" value={tasks.failed} hint={`of ${tasks.total} tasks`} icon={XCircle} href="/tasks" tone={tasks.failed > 0 ? "danger" : "neutral"} />
        <SummaryCard
          title="CPU available"
          value={`${formatCores(resources.cpu_cores.available)} cores`}
          hint={`${formatCores(resources.cpu_cores.reserved)} reserved of ${formatCores(resources.cpu_cores.online)} online`}
          icon={Cpu}
        />
        <SummaryCard
          title="Memory available"
          value={formatMiB(resources.memory_mib.available)}
          hint={`${formatMiB(resources.memory_mib.reserved)} reserved of ${formatMiB(resources.memory_mib.online)} online`}
          icon={MemoryStick}
        />
      </section>
      {noNodes ? (
        <EmptyState title="No nodes yet" description="The cluster has no registered nodes. Start an agent and it will appear here within one heartbeat." />
      ) : null}
    </>
  );
}

export function DashboardView() {
  const [windowIndex, setWindowIndex] = useState(2);
  const selected = WINDOWS[windowIndex] ?? WINDOWS[2];
  const summaryQuery = useClusterSummary({ windowHours: selected.hours, bucketMinutes: selected.bucketMinutes, recent: 8 });
  const nodesQuery = useNodes();
  const nodes = flattenPages(nodesQuery.data);

  return (
    <>
      <PageHeader
        title="Dashboard"
        description="Live state of the cluster."
        actions={
          <>
            <label htmlFor="window" className="text-sm text-muted-foreground">
              Time window
            </label>
            <Select id="window" value={windowIndex} onChange={(event) => setWindowIndex(Number(event.target.value))} className="w-40">
              {WINDOWS.map((option, index) => (
                <option key={option.hours} value={index}>
                  {option.label}
                </option>
              ))}
            </Select>
          </>
        }
      />
      <QueryView query={summaryQuery} label="Loading cluster summary" rows={6}>
        {(summary) => (
          <>
            <Overview summary={summary} />
            <section aria-label="Charts" className="grid gap-4 lg:grid-cols-2">
              <ErrorBoundary>
                <MetricCard title="Node utilisation" description="CPU and memory from each node's latest heartbeat">
                  {nodes.length === 0 ? <p className="text-sm text-muted-foreground">No nodes are reporting.</p> : <UtilizationChart nodes={nodes} />}
                </MetricCard>
              </ErrorBoundary>
              <ErrorBoundary>
                <MetricCard title="Cluster capacity" description="Reserved by placed tasks, still available, and offline">
                  {summary.nodes.total === 0 ? <p className="text-sm text-muted-foreground">No capacity: no nodes.</p> : <CapacityChart resources={summary.resources} />}
                </MetricCard>
              </ErrorBoundary>
              <ErrorBoundary>
                <MetricCard title="Task execution" description={`Created, succeeded and failed per ${selected.bucketMinutes} minutes`}>
                  {hasActivity(summary.activity, ["created", "succeeded", "failed"]) ? (
                    <TaskTrendChart buckets={summary.activity} bucketMinutes={summary.bucket_minutes} />
                  ) : (
                    <p className="text-sm text-muted-foreground">No task activity in this window.</p>
                  )}
                </MetricCard>
              </ErrorBoundary>
              <ErrorBoundary>
                <MetricCard title="Task status" description="All tasks by current status">
                  {summary.tasks.total === 0 ? <p className="text-sm text-muted-foreground">No tasks yet.</p> : <StatusDistributionChart tasks={summary.tasks} />}
                </MetricCard>
              </ErrorBoundary>
              <ErrorBoundary>
                <MetricCard title="Scheduler activity" description="Placed versus unschedulable decisions">
                  {hasActivity(summary.activity, ["placed", "unschedulable"]) ? (
                    <SchedulerActivityChart buckets={summary.activity} bucketMinutes={summary.bucket_minutes} />
                  ) : (
                    <p className="text-sm text-muted-foreground">The scheduler made no decisions in this window.</p>
                  )}
                </MetricCard>
              </ErrorBoundary>
              <NodeBriefList title="Recent registrations" nodes={summary.recent.registrations} empty="No node has registered yet." />
            </section>
            <section aria-label="Recent activity" className="grid gap-4 xl:grid-cols-2">
              <FinishedTaskTable title="Recent executions" tasks={summary.recent.executions} empty="No task has finished yet." />
              <FinishedTaskTable title="Recent failures" tasks={summary.recent.failures} empty="No task has failed." />
            </section>
            <MetricCard title="Recent scheduler decisions" action={<Link href="/scheduler" className="text-xs hover:underline">All decisions</Link>}>
              <PlacementTable placements={summary.recent.placements} />
            </MetricCard>
          </>
        )}
      </QueryView>
    </>
  );
}
