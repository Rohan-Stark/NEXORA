"use client";

import { cloneElement, type ReactElement, type ReactNode } from "react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { formatMiB, formatTime } from "@/lib/format";
import type { ActivityBucket, ClusterSummary, MetricsSample, NodeSummary } from "@/lib/schemas";

const COLORS = {
  primary: "hsl(var(--primary))",
  success: "hsl(var(--success))",
  danger: "hsl(var(--destructive))",
  warning: "hsl(var(--warning))",
  info: "hsl(var(--info))",
  muted: "hsl(var(--muted-foreground))",
};

const AXIS = { fontSize: 11, fill: "hsl(var(--muted-foreground))" };
const TOOLTIP = {
  contentStyle: {
    background: "hsl(var(--card))",
    border: "1px solid hsl(var(--border))",
    borderRadius: 6,
    fontSize: 12,
    color: "hsl(var(--card-foreground))",
  },
};

function Frame({ label, summary, height = 240, children }: { label: string; summary: string; height?: number; children: ReactNode }) {
  return (
    <figure aria-label={`${label}. ${summary}`} className="m-0">
      <div aria-hidden="true" style={{ height }}>
        <ResponsiveContainer width="100%" height="100%">
          {cloneElement(children as ReactElement<{ accessibilityLayer?: boolean }>, { accessibilityLayer: false })}
        </ResponsiveContainer>
      </div>
    </figure>
  );
}

function bucketLabel(iso: string, spanMinutes: number): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  if (spanMinutes >= 1440) return date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  return date.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", hour12: false });
}

export function hasActivity(buckets: ActivityBucket[], keys: (keyof ActivityBucket)[]): boolean {
  return buckets.some((bucket) => keys.some((key) => Number(bucket[key]) > 0));
}

/** CPU and memory utilisation per node, from each node's latest heartbeat. */
export function UtilizationChart({ nodes }: { nodes: NodeSummary[] }) {
  const data = nodes.map((node) => ({
    name: node.hostname,
    cpu: node.latest_metrics?.cpu_usage_percent ?? 0,
    memory: node.latest_metrics?.ram_usage_percent ?? 0,
  }));
  const summary = data.map((row) => `${row.name}: CPU ${row.cpu.toFixed(0)}%, memory ${row.memory.toFixed(0)}%`).join("; ");
  return (
    <Frame label="CPU and memory utilisation per node" summary={summary}>
      <BarChart data={data} margin={{ left: -16, right: 8, top: 8 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" />
        <XAxis dataKey="name" tick={AXIS} interval={0} />
        <YAxis domain={[0, 100]} unit="%" tick={AXIS} />
        <Tooltip {...TOOLTIP} formatter={(value: number) => `${value.toFixed(1)}%`} />
        <Legend wrapperStyle={{ fontSize: 12 }} />
        <Bar dataKey="cpu" name="CPU" fill={COLORS.primary} radius={[3, 3, 0, 0]} />
        <Bar dataKey="memory" name="Memory" fill={COLORS.info} radius={[3, 3, 0, 0]} />
      </BarChart>
    </Frame>
  );
}

/** Tasks created, succeeded and failed per time bucket. */
export function TaskTrendChart({ buckets, bucketMinutes }: { buckets: ActivityBucket[]; bucketMinutes: number }) {
  const data = buckets.map((bucket) => ({ ...bucket, label: bucketLabel(bucket.start, bucketMinutes) }));
  const total = (key: "created" | "succeeded" | "failed") => buckets.reduce((sum, bucket) => sum + bucket[key], 0);
  return (
    <Frame
      label="Task execution trend"
      summary={`In this window ${total("created")} created, ${total("succeeded")} succeeded, ${total("failed")} failed.`}
    >
      <AreaChart data={data} margin={{ left: -16, right: 8, top: 8 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" />
        <XAxis dataKey="label" tick={AXIS} minTickGap={24} />
        <YAxis allowDecimals={false} tick={AXIS} />
        <Tooltip {...TOOLTIP} />
        <Legend wrapperStyle={{ fontSize: 12 }} />
        <Area type="monotone" dataKey="created" name="Created" stroke={COLORS.info} fill={COLORS.info} fillOpacity={0.15} />
        <Area type="monotone" dataKey="succeeded" name="Succeeded" stroke={COLORS.success} fill={COLORS.success} fillOpacity={0.2} />
        <Area type="monotone" dataKey="failed" name="Failed" stroke={COLORS.danger} fill={COLORS.danger} fillOpacity={0.2} />
      </AreaChart>
    </Frame>
  );
}

/** Scheduler decisions per time bucket: placed versus unschedulable. */
export function SchedulerActivityChart({ buckets, bucketMinutes }: { buckets: ActivityBucket[]; bucketMinutes: number }) {
  const data = buckets.map((bucket) => ({ ...bucket, label: bucketLabel(bucket.start, bucketMinutes) }));
  const placed = buckets.reduce((sum, bucket) => sum + bucket.placed, 0);
  const stuck = buckets.reduce((sum, bucket) => sum + bucket.unschedulable, 0);
  return (
    <Frame label="Scheduler activity" summary={`${placed} placements and ${stuck} unschedulable decisions in this window.`}>
      <BarChart data={data} margin={{ left: -16, right: 8, top: 8 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" />
        <XAxis dataKey="label" tick={AXIS} minTickGap={24} />
        <YAxis allowDecimals={false} tick={AXIS} />
        <Tooltip {...TOOLTIP} />
        <Legend wrapperStyle={{ fontSize: 12 }} />
        <Bar dataKey="placed" name="Placed" stackId="decisions" fill={COLORS.success} />
        <Bar dataKey="unschedulable" name="Unschedulable" stackId="decisions" fill={COLORS.warning} />
      </BarChart>
    </Frame>
  );
}

const STATUS_COLORS: Record<string, string> = {
  created: COLORS.muted,
  queued: COLORS.warning,
  assigned: COLORS.info,
  running: COLORS.primary,
  success: COLORS.success,
  failed: COLORS.danger,
};

/** Tasks by status. */
export function StatusDistributionChart({ tasks }: { tasks: ClusterSummary["tasks"] }) {
  const data = (["created", "queued", "assigned", "running", "success", "failed"] as const)
    .map((status) => ({ name: status, value: tasks[status] }))
    .filter((row) => row.value > 0);
  const summary = data.map((row) => `${row.name} ${row.value}`).join(", ");
  return (
    <Frame label="Task status distribution" summary={summary}>
      <PieChart>
        <Pie data={data} rootTabIndex={-1} dataKey="value" nameKey="name" innerRadius={50} outerRadius={85} paddingAngle={2}>
          {data.map((row) => (
            <Cell key={row.name} fill={STATUS_COLORS[row.name]} />
          ))}
        </Pie>
        <Tooltip {...TOOLTIP} />
        <Legend wrapperStyle={{ fontSize: 12 }} />
      </PieChart>
    </Frame>
  );
}

/** Reserved, available and offline share of total CPU and memory. */
export function CapacityChart({ resources }: { resources: ClusterSummary["resources"] }) {
  const row = (name: string, capacity: ClusterSummary["resources"]["cpu_cores"], unit: (n: number) => string) => {
    const total = capacity.total || 1;
    return {
      name,
      reserved: (capacity.reserved / total) * 100,
      available: (capacity.available / total) * 100,
      offline: ((capacity.total - capacity.online) / total) * 100,
      detail: `${unit(capacity.reserved)} reserved, ${unit(capacity.available)} available of ${unit(capacity.total)}`,
    };
  };
  const data = [row("CPU", resources.cpu_cores, (n) => `${+n.toFixed(2)} cores`), row("Memory", resources.memory_mib, formatMiB)];
  return (
    <Frame label="Cluster capacity" summary={data.map((entry) => `${entry.name}: ${entry.detail}`).join("; ")} height={160}>
      <BarChart data={data} layout="vertical" margin={{ left: 8, right: 16, top: 4 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" horizontal={false} />
        <XAxis type="number" domain={[0, 100]} unit="%" tick={AXIS} />
        <YAxis type="category" dataKey="name" tick={AXIS} width={64} />
        <Tooltip {...TOOLTIP} formatter={(value: number) => `${value.toFixed(1)}%`} />
        <Legend wrapperStyle={{ fontSize: 12 }} />
        <Bar dataKey="reserved" name="Reserved" stackId="capacity" fill={COLORS.primary} />
        <Bar dataKey="available" name="Available" stackId="capacity" fill={COLORS.success} />
        <Bar dataKey="offline" name="Offline" stackId="capacity" fill={COLORS.muted} />
      </BarChart>
    </Frame>
  );
}

/** One node's recent heartbeat metrics. */
export function MetricsHistoryChart({ samples }: { samples: MetricsSample[] }) {
  const data = samples.map((sample) => ({
    time: formatTime(sample.recorded_at),
    cpu: sample.cpu_usage_percent,
    memory: sample.ram_usage_percent,
    disk: sample.disk_usage_percent,
  }));
  const last = samples[samples.length - 1];
  return (
    <Frame
      label="Node utilisation history"
      summary={
        last
          ? `${samples.length} samples; latest CPU ${last.cpu_usage_percent.toFixed(0)}%, memory ${last.ram_usage_percent.toFixed(0)}%, disk ${last.disk_usage_percent.toFixed(0)}%.`
          : "No samples."
      }
    >
      <LineChart data={data} margin={{ left: -16, right: 8, top: 8 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" />
        <XAxis dataKey="time" tick={AXIS} minTickGap={32} />
        <YAxis domain={[0, 100]} unit="%" tick={AXIS} />
        <Tooltip {...TOOLTIP} formatter={(value: number) => `${value.toFixed(1)}%`} />
        <Legend wrapperStyle={{ fontSize: 12 }} />
        <Line type="monotone" dataKey="cpu" name="CPU" stroke={COLORS.primary} dot={false} strokeWidth={2} />
        <Line type="monotone" dataKey="memory" name="Memory" stroke={COLORS.info} dot={false} strokeWidth={2} />
        <Line type="monotone" dataKey="disk" name="Disk" stroke={COLORS.warning} dot={false} strokeWidth={2} />
      </LineChart>
    </Frame>
  );
}
