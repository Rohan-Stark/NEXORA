"use client";

import { useState } from "react";
import { useSearchParams } from "next/navigation";

import { SchedulerActivityChart, hasActivity } from "@/components/charts";
import { MetricCard, Stat } from "@/components/metric-card";
import { PageHeader } from "@/components/page-header";
import { PlacementTable } from "@/components/placement-table";
import { ErrorBoundary, ErrorState, LoadingState, QueryView } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { SummaryCard } from "@/components/summary-card";
import { Timestamp } from "@/components/timestamp";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/input";
import { flattenPages, useClusterSummary, useExplanation, usePlacements, useSchedulerMetrics, useSchedulerStatus } from "@/hooks/queries";
import { formatDuration, formatNumber, titleCase } from "@/lib/format";
import type { PlacementExplanation } from "@/lib/schemas";

function Explanation({ taskId, onClose }: { taskId: string; onClose: () => void }) {
  const query = useExplanation(taskId);
  return (
    <MetricCard
      title="Placement explanation"
      description="Which nodes were considered, which filters rejected them, and how the rest scored"
      action={<Button variant="ghost" size="sm" onClick={onClose}>Close</Button>}
    >
      {query.isPending ? <LoadingState label="Loading explanation" rows={3} /> : null}
      {query.isError ? <ErrorState error={query.error} onRetry={() => void query.refetch()} /> : null}
      {query.data ? <ExplanationBody explanation={query.data} /> : null}
    </MetricCard>
  );
}

export function ExplanationBody({ explanation }: { explanation: PlacementExplanation }) {
  const document = explanation.explanation;
  return (
    <div className="space-y-4 text-sm">
      <p>
        <StatusBadge kind="placement" status={explanation.outcome} />{" "}
        <span className="ml-2">{document.summary}</span>
      </p>
      <dl className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Strategy" value={explanation.strategy} />
        <Stat label="Selected" value={explanation.selected_hostname ?? "none"} />
        <Stat label="Considered" value={`${document.evaluated} node(s), ${document.feasible} feasible`} />
        <Stat label="Decided" value={<Timestamp value={explanation.decided_at} />} />
      </dl>
      {document.reasons.length > 0 ? (
        <ul className="list-disc space-y-1 pl-5 text-xs text-muted-foreground">
          {document.reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      ) : null}
      <div className="space-y-3">
        {document.candidates.map((candidate) => (
          <div key={candidate.node_id} className="rounded-md border p-3">
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium">{candidate.hostname}</span>
              <span className="text-xs">
                {candidate.accepted ? `accepted, score ${candidate.score?.toFixed(1) ?? "-"}` : `rejected: ${candidate.rejections.join(", ")}`}
              </span>
            </div>
            <ul className="mt-2 grid gap-1 text-xs md:grid-cols-2">
              {candidate.filters.map((filter) => (
                <li key={filter.name} className="flex gap-2">
                  <span aria-hidden="true">{filter.passed ? "✓" : "✗"}</span>
                  <span className="sr-only">{filter.passed ? "passed" : "failed"}</span>
                  <span>
                    <span className="font-medium">{titleCase(filter.name)}</span>{" "}
                    <span className="text-muted-foreground">{filter.detail}</span>
                  </span>
                </li>
              ))}
            </ul>
            {candidate.components.length > 0 ? (
              <ul className="mt-2 grid gap-1 text-xs md:grid-cols-2">
                {candidate.components.map((component) => (
                  <li key={component.name}>
                    <span className="font-medium">{titleCase(component.name)}</span>: {component.value.toFixed(2)} × {component.weight.toFixed(2)} ={" "}
                    {component.weighted.toFixed(2)} <span className="text-muted-foreground">{component.detail}</span>
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        ))}
      </div>
      {document.truncated ? <p className="text-xs text-muted-foreground">The explanation was truncated to the most relevant candidates.</p> : null}
    </div>
  );
}

export function SchedulerView() {
  const params = useSearchParams();
  const [outcome, setOutcome] = useState<"" | "placed" | "unschedulable">("");
  const [explained, setExplained] = useState<string | null>(params.get("task"));
  const status = useSchedulerStatus();
  const metrics = useSchedulerMetrics();
  const summary = useClusterSummary({ windowHours: 24, bucketMinutes: 60, recent: 1 });
  const history = usePlacements({ outcome: outcome || undefined });

  return (
    <>
      <PageHeader title="Scheduler" description="How tasks are being placed on nodes." />
      <QueryView query={status} label="Loading scheduler status" rows={2}>
        {(data) => (
          <section aria-label="Scheduler status" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <SummaryCard
              title="Scheduling loop"
              value={data.loop_running ? "Running" : data.enabled ? "Idle" : "Disabled"}
              hint={`every ${data.interval_seconds}s · version ${data.version}`}
              tone={data.loop_running ? "success" : "warning"}
            />
            <SummaryCard title="Strategy" value={titleCase(data.strategy)} hint={data.failover_enabled ? "failover enabled" : "failover disabled"} />
            <SummaryCard
              title="Container runtime"
              value={data.require_container_runtime ? "Required" : "Not required"}
              hint="nodes without Docker are skipped when required"
            />
            <SummaryCard
              title="Last cycle"
              value={data.last_cycle ? `${data.last_cycle.placed} placed` : "none yet"}
              hint={
                data.last_cycle
                  ? `${data.last_cycle.considered} considered · ${data.last_cycle.unschedulable} unschedulable · ${formatDuration(data.last_cycle.duration_seconds)}`
                  : "no cycle has run in this process"
              }
            />
            <div className="sm:col-span-2 xl:col-span-4">
              <MetricCard title="Scoring weights" description="Relative importance of each score component">
                <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                  {Object.entries(data.weights).map(([name, weight]) => (
                    <li key={name} className="text-sm">
                      <span className="font-medium">{titleCase(name)}</span> <span className="text-muted-foreground">{(weight * 100).toFixed(0)}%</span>
                    </li>
                  ))}
                </ul>
                {data.last_cycle_at ? (
                  <p className="mt-3 text-xs text-muted-foreground">
                    Last cycle <Timestamp value={data.last_cycle_at} />
                  </p>
                ) : null}
              </MetricCard>
            </div>
          </section>
        )}
      </QueryView>
      <section aria-label="Scheduler metrics" className="grid gap-4 lg:grid-cols-2">
        <MetricCard title="Decisions" description="Counted by this coordinator process since it started">
          <QueryView query={metrics} rows={3}>
            {(data) => (
              <dl className="grid grid-cols-2 gap-3 md:grid-cols-3">
                <Stat label="Placements succeeded" value={formatNumber(data.scheduler_success_total)} />
                <Stat label="Placements failed" value={formatNumber(data.scheduler_failure_total)} />
                <Stat label="Reschedules" value={formatNumber(data.reschedule_count)} />
                <Stat label="Avg decision time" value={formatDuration(data.placement_duration.avg_seconds)} />
                <Stat label="p95 decision time" value={formatDuration(data.placement_duration.p95_seconds)} />
                <Stat label="Avg feasible nodes" value={data.candidate_count.avg} />
                <div className="col-span-2 md:col-span-3">
                  <dt className="text-xs text-muted-foreground">Nodes filtered out, by reason</dt>
                  <dd className="text-sm">
                    {Object.keys(data.node_filter_count.by_code).length === 0
                      ? "none"
                      : Object.entries(data.node_filter_count.by_code)
                          .map(([code, count]) => `${titleCase(code)} ${count}`)
                          .join(" · ")}
                  </dd>
                </div>
              </dl>
            )}
          </QueryView>
        </MetricCard>
        <ErrorBoundary>
          <MetricCard title="Activity (24 hours)" description="Placed versus unschedulable decisions per hour">
            <QueryView query={summary} rows={3}>
              {(data) =>
                hasActivity(data.activity, ["placed", "unschedulable"]) ? (
                  <SchedulerActivityChart buckets={data.activity} bucketMinutes={data.bucket_minutes} />
                ) : (
                  <p className="text-sm text-muted-foreground">No scheduling decisions in the last 24 hours.</p>
                )
              }
            </QueryView>
          </MetricCard>
        </ErrorBoundary>
      </section>
      {explained ? <Explanation taskId={explained} onClose={() => setExplained(null)} /> : null}
      <section aria-labelledby="history-title" className="space-y-3">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <h2 id="history-title" className="text-base font-semibold">Placement history</h2>
          <div className="space-y-1">
            <label htmlFor="outcome" className="text-xs text-muted-foreground">Outcome</label>
            <Select id="outcome" value={outcome} onChange={(event) => setOutcome(event.target.value as "" | "placed" | "unschedulable")} className="w-44">
              <option value="">All</option>
              <option value="placed">Placed</option>
              <option value="unschedulable">Unschedulable</option>
            </Select>
          </div>
        </div>
        <QueryView query={history} label="Loading history" rows={6}>
          {(data) => (
            <>
              <PlacementTable placements={flattenPages(data)} onExplain={setExplained} showStrategy />
              {history.hasNextPage ? (
                <div className="flex justify-center">
                  <Button variant="outline" onClick={() => void history.fetchNextPage()} disabled={history.isFetchingNextPage}>
                    {history.isFetchingNextPage ? "Loading..." : "Load more"}
                  </Button>
                </div>
              ) : null}
            </>
          )}
        </QueryView>
      </section>
    </>
  );
}
