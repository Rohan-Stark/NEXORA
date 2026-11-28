"use client";

import { FinishedTaskTable, NodeBriefList } from "@/views/dashboard-view";
import { HealthCard } from "@/components/health-card";
import { PageHeader } from "@/components/page-header";
import { QueryView } from "@/components/states";
import { MetricCard, Stat } from "@/components/metric-card";
import { Timestamp } from "@/components/timestamp";
import { useClusterSummary, useHealth, useSchedulerStatus } from "@/hooks/queries";
import { formatDuration } from "@/lib/format";

/** Latency above which the console flags the coordinator as slow (round trip through the proxy). */
export const SLOW_LATENCY_MS = 1000;

export function HealthView() {
  const health = useHealth();
  const summary = useClusterSummary({ windowHours: 24, bucketMinutes: 60, recent: 8 });
  const scheduler = useSchedulerStatus();

  return (
    <>
      <PageHeader title="Health" description="Is the platform working, and if not, where?" />
      <QueryView query={health} label="Checking the coordinator" rows={2}>
        {(data) => (
          <section aria-label="Platform health" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <HealthCard
              title="Coordinator"
              status={data.status}
              detail={`Version ${data.version} · answered in ${data.latencyMs} ms${data.latencyMs > SLOW_LATENCY_MS ? " (slow)" : ""}`}
            />
            <HealthCard
              title="PostgreSQL"
              status={data.checks?.postgres ?? "error"}
              kind="check"
              detail={data.checks?.postgres === "ok" ? "Tasks and nodes can be read and written." : "State cannot be read or written."}
            />
            <HealthCard
              title="Redis"
              status={data.checks?.redis ?? "error"}
              kind="check"
              detail={data.checks?.redis === "ok" ? "Live heartbeat state is available." : "Running degraded: heartbeats fall back to PostgreSQL."}
            />
            <QueryView query={scheduler} rows={1}>
              {(status) => (
                <HealthCard
                  title="Scheduler"
                  status={status.loop_running ? "ok" : status.enabled ? "degraded" : "unavailable"}
                  detail={
                    status.last_cycle_at
                      ? `Last cycle placed ${status.last_cycle?.placed ?? 0} in ${formatDuration(status.last_cycle?.duration_seconds)}.`
                      : status.loop_running
                        ? "Running; no cycle has completed yet."
                        : "The scheduling loop is not running in this process."
                  }
                />
              )}
            </QueryView>
          </section>
        )}
      </QueryView>
      <QueryView query={summary} label="Loading node liveness" rows={4}>
        {(data) => (
          <>
            <MetricCard title="Node liveness" description="How silent nodes are detected">
              <dl className="grid grid-cols-2 gap-3 md:grid-cols-5">
                <Stat label="Heartbeat every" value={`${data.liveness.heartbeat_interval_seconds}s`} />
                <Stat label="Stale after" value={`${data.liveness.stale_after_seconds}s`} />
                <Stat label="Offline after" value={`${data.liveness.offline_after_seconds}s`} />
                <Stat label="Stale nodes" value={data.nodes.stale} />
                <Stat label="Offline nodes" value={data.nodes.offline} />
              </dl>
              <p className="mt-3 text-xs text-muted-foreground">
                Generated <Timestamp value={data.generated_at} />
              </p>
            </MetricCard>
            <section aria-label="Node findings" className="grid gap-4 lg:grid-cols-3">
              <NodeBriefList title="Unresponsive nodes" nodes={data.unresponsive_nodes} empty="Every node is reporting." />
              <NodeBriefList title="Stale nodes" nodes={data.stale_nodes} empty="No node is overdue." />
              <NodeBriefList title="Recently recovered" nodes={data.recovered_nodes} empty="No node recovered in the last 30 minutes." />
            </section>
            <FinishedTaskTable title="Recent failures" tasks={data.recent.failures} empty="No task has failed." />
          </>
        )}
      </QueryView>
    </>
  );
}
