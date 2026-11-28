"use client";

import { useState } from "react";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";

import { MetricsHistoryChart } from "@/components/charts";
import { MetricCard, Stat } from "@/components/metric-card";
import { PageHeader } from "@/components/page-header";
import { ResourceBar } from "@/components/resource-bar";
import { ErrorBoundary, QueryView } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { TaskTable } from "@/components/task-table";
import { Timestamp } from "@/components/timestamp";
import { Select } from "@/components/ui/input";
import { flattenPages, useNode, useTasks } from "@/hooks/queries";
import { formatCores, formatMiB, percentOf } from "@/lib/format";

const HISTORY_OPTIONS = [
  { label: "Last 15 minutes", minutes: 15 },
  { label: "Last hour", minutes: 60 },
  { label: "Last 6 hours", minutes: 360 },
  { label: "Last 24 hours", minutes: 1440 },
] as const;

export function NodeDetailView({ id }: { id: string }) {
  const [minutes, setMinutes] = useState<number>(60);
  const query = useNode(id, minutes);
  const tasksQuery = useTasks({ nodeId: id });

  return (
    <>
      <Link href="/nodes" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:underline">
        <ArrowLeft aria-hidden="true" className="size-4" /> All nodes
      </Link>
      <QueryView query={query} label="Loading node" rows={6}>
        {(node) => (
          <>
            <PageHeader
              title={node.hostname}
              description={`${node.ip_address} · ${node.os_type}${node.os_version ? ` ${node.os_version}` : ""} · ${node.arch}`}
              actions={<StatusBadge kind="node" status={node.status} />}
            />
            <section aria-label="Node facts" className="grid gap-4 lg:grid-cols-3">
              <MetricCard title="Hardware">
                <dl className="grid grid-cols-2 gap-3">
                  <Stat label="CPU cores" value={node.cpu_cores} />
                  <Stat label="Memory" value={formatMiB(node.ram_total_mib)} />
                  <Stat label="GPU" value={node.gpu_present ? (node.gpu_model ?? "yes") : "none"} />
                  <Stat label="Docker" value={node.docker_available ? "available" : "not available"} />
                </dl>
              </MetricCard>
              <MetricCard title="Agent">
                <dl className="grid grid-cols-2 gap-3">
                  <Stat label="Version" value={node.agent_version} />
                  <Stat label="Registered" value={<Timestamp value={node.registered_at} />} />
                  <Stat label="Last seen" value={<Timestamp value={node.last_seen_at} />} />
                  <Stat label="Status since" value={<Timestamp value={node.status_changed_at} />} />
                </dl>
              </MetricCard>
              <MetricCard title="Allocation" description="Resources reserved by tasks placed here">
                <div className="space-y-3">
                  <ResourceBar
                    label="Reserved CPU"
                    percent={percentOf(node.allocation.reserved_cpu_cores, node.cpu_cores)}
                    detail={`${formatCores(node.allocation.reserved_cpu_cores)} of ${node.cpu_cores} cores`}
                  />
                  <ResourceBar
                    label="Reserved memory"
                    percent={percentOf(node.allocation.reserved_memory_mib, node.ram_total_mib)}
                    detail={`${formatMiB(node.allocation.reserved_memory_mib)} of ${formatMiB(node.ram_total_mib)}`}
                  />
                  <p className="text-xs text-muted-foreground">
                    {node.allocation.active_tasks} active task(s){node.allocation.gpu_reserved ? " · GPU reserved" : ""}
                  </p>
                </div>
              </MetricCard>
            </section>
            <section aria-label="Current usage" className="grid gap-4 md:grid-cols-4">
              <ResourceBar label="CPU" percent={node.latest_metrics?.cpu_usage_percent} />
              <ResourceBar label="Memory" percent={node.latest_metrics?.ram_usage_percent} />
              <ResourceBar label="Disk" percent={node.latest_metrics?.disk_usage_percent} />
              <ResourceBar label="GPU" percent={node.latest_metrics?.gpu_usage_percent} />
            </section>
            <ErrorBoundary>
              <MetricCard
                title="Utilisation history"
                description="From the node's heartbeats"
                action={
                  <Select aria-label="History window" value={minutes} onChange={(event) => setMinutes(Number(event.target.value))} className="w-44">
                    {HISTORY_OPTIONS.map((option) => (
                      <option key={option.minutes} value={option.minutes}>
                        {option.label}
                      </option>
                    ))}
                  </Select>
                }
              >
                {node.metrics_history.length === 0 ? (
                  <p className="text-sm text-muted-foreground">No heartbeat samples in this window.</p>
                ) : (
                  <MetricsHistoryChart samples={node.metrics_history} />
                )}
              </MetricCard>
            </ErrorBoundary>
          </>
        )}
      </QueryView>
      <section aria-labelledby="node-tasks">
        <h2 id="node-tasks" className="mb-2 text-base font-semibold">Tasks on this node</h2>
        <QueryView query={tasksQuery} label="Loading tasks" rows={3}>
          {(data) => <TaskTable tasks={flattenPages(data)} emptyHint="No task has been placed on this node." />}
        </QueryView>
      </section>
    </>
  );
}
