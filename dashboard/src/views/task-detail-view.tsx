"use client";

import Link from "next/link";
import { ArrowLeft, ExternalLink } from "lucide-react";

import { LogViewer } from "@/components/log-viewer";
import { MetricCard, Stat } from "@/components/metric-card";
import { PageHeader } from "@/components/page-header";
import { QueryView } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { Timestamp } from "@/components/timestamp";
import { buttonVariants } from "@/components/ui/button";
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useNodes, flattenPages, useTask } from "@/hooks/queries";
import { formatBytes, formatCores, formatDuration, formatMiB, shortId, titleCase } from "@/lib/format";
import type { TaskDetail } from "@/lib/schemas";

function ResultCard({ task, nodeName }: { task: TaskDetail; nodeName: (id: string) => string }) {
  const result = task.result;
  if (!result) {
    return (
      <MetricCard title="Result">
        <p className="text-sm text-muted-foreground">
          {task.status === "success" || task.status === "failed" ? "No result was recorded." : "The task has not finished yet."}
        </p>
      </MetricCard>
    );
  }
  const container = (result.container ?? {}) as Record<string, unknown>;
  return (
    <MetricCard title="Result" description={result.success ? "Completed successfully" : "Did not succeed"}>
      <dl className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Termination" value={titleCase(result.termination_reason)} />
        <Stat label="Exit code" value={result.exit_code ?? "-"} />
        <Stat label="Duration" value={formatDuration(result.duration_seconds)} />
        <Stat label="Attempt" value={result.attempt} />
        <Stat label="Node" value={<Link href={`/nodes/${result.node_id}`} className="hover:underline">{nodeName(result.node_id)}</Link>} />
        <Stat label="Output" value={formatBytes(result.output_bytes)} />
        {result.failure_category ? <Stat label="Failure category" value={titleCase(result.failure_category)} /> : null}
        {result.retryable !== null && result.retryable !== undefined ? <Stat label="Retryable" value={result.retryable ? "yes" : "no"} /> : null}
        {typeof container.image === "string" ? <Stat label="Image" value={container.image} /> : null}
        {typeof container.peak_memory_mib === "number" ? <Stat label="Peak memory" value={formatMiB(container.peak_memory_mib)} /> : null}
        {container.oom_killed === true ? <Stat label="OOM killed" value="yes" /> : null}
      </dl>
      {result.error_message ? (
        <p role="alert" className="mt-3 rounded-md border border-destructive/40 bg-destructive/10 p-2 text-sm">{result.error_message}</p>
      ) : null}
      {result.recovery ? <p className="mt-2 text-sm text-muted-foreground">Suggested action: {result.recovery}</p> : null}
    </MetricCard>
  );
}

export function TaskDetailView({ id }: { id: string }) {
  const query = useTask(id);
  const nodesQuery = useNodes();
  const names = Object.fromEntries(flattenPages(nodesQuery.data).map((node) => [node.id, node.hostname]));
  const nodeName = (nodeId: string) => names[nodeId] ?? shortId(nodeId);

  return (
    <>
      <Link href="/tasks" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:underline">
        <ArrowLeft aria-hidden="true" className="size-4" /> All tasks
      </Link>
      <QueryView query={query} label="Loading task" rows={6}>
        {(task) => (
          <>
            <PageHeader
              title={task.name}
              description={`${task.id}${task.status_reason ? ` · ${task.status_reason}` : ""}`}
              actions={<StatusBadge kind="task" status={task.status} />}
            />
            <section aria-label="Task facts" className="grid gap-4 lg:grid-cols-3">
              <MetricCard title="Definition">
                <dl className="grid grid-cols-2 gap-3">
                  <Stat label="Image" value={<span className="break-all font-mono text-xs">{task.image}</span>} />
                  <Stat label="Type" value={task.task_type} />
                  <Stat label="Priority" value={task.priority} />
                  <Stat label="Timeout" value={formatDuration(task.timeout_seconds)} />
                  <Stat label="Attempts" value={`${task.run_count} used of ${task.max_attempts}`} />
                  <Stat label="Current attempt" value={task.attempt} />
                </dl>
                {task.command ? (
                  <p className="mt-3 break-all rounded-md bg-muted p-2 font-mono text-xs" aria-label="Command">{task.command.join(" ")}</p>
                ) : null}
              </MetricCard>
              <MetricCard title="Requirements">
                <dl className="grid grid-cols-2 gap-3">
                  <Stat label="CPU" value={`${formatCores(task.required_resources.cpu_cores)} cores`} />
                  <Stat label="Memory" value={formatMiB(task.required_resources.memory_mib)} />
                  <Stat label="GPU" value={task.required_resources.gpu ? (task.required_resources.gpu_model ?? "required") : "not required"} />
                  <Stat label="OS" value={task.required_resources.os_type ?? "any"} />
                </dl>
                {Object.keys(task.environment).length > 0 ? (
                  <p className="mt-3 text-xs text-muted-foreground">Environment: {Object.keys(task.environment).join(", ")}</p>
                ) : null}
              </MetricCard>
              <MetricCard title="Timeline">
                <dl className="grid grid-cols-2 gap-3">
                  <Stat label="Created" value={<Timestamp value={task.created_at} />} />
                  <Stat label="Started" value={<Timestamp value={task.started_at} />} />
                  <Stat label="Completed" value={<Timestamp value={task.completed_at} />} />
                  <Stat
                    label="Node"
                    value={
                      task.assigned_node_id ? (
                        <Link href={`/nodes/${task.assigned_node_id}`} className="hover:underline">{nodeName(task.assigned_node_id)}</Link>
                      ) : (
                        "not assigned"
                      )
                    }
                  />
                </dl>
              </MetricCard>
            </section>
            <ResultCard task={task} nodeName={nodeName} />
            <MetricCard title="Placement" description="Why the scheduler chose this node">
              {task.placement ? (
                <div className="space-y-2 text-sm">
                  <p>
                    <StatusBadge kind="placement" status={task.placement.outcome} /> <span className="ml-2">{task.placement.summary}</span>
                  </p>
                  <p className="text-xs text-muted-foreground">Strategy {task.placement.strategy} · {task.placement.candidates.length} node(s) considered</p>
                  <ul className="space-y-1 text-xs">
                    {task.placement.candidates.map((candidate) => (
                      <li key={candidate.node_id}>
                        <span className="font-medium">{candidate.hostname}</span>{" "}
                        {candidate.accepted ? `scored ${candidate.score?.toFixed(1) ?? "-"}` : `rejected: ${candidate.rejections.join(", ")}`}
                      </li>
                    ))}
                  </ul>
                  <Link href={`/scheduler?task=${task.id}`} className="text-xs underline">Full explanation in the scheduler view</Link>
                </div>
              ) : (
                <p className="text-sm text-muted-foreground">The scheduler has not decided about this task yet.</p>
              )}
            </MetricCard>
            <MetricCard title="Status history">
              {task.events.length === 0 ? (
                <p className="text-sm text-muted-foreground">No events.</p>
              ) : (
                <Table>
                  <TableCaption>Task status transitions</TableCaption>
                  <TableHeader>
                    <TableRow>
                      <TableHead>When</TableHead>
                      <TableHead>From</TableHead>
                      <TableHead>To</TableHead>
                      <TableHead>Attempt</TableHead>
                      <TableHead>Node</TableHead>
                      <TableHead>Reason</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {task.events.map((event, index) => (
                      <TableRow key={`${event.occurred_at}-${index}`}>
                        <TableCell><Timestamp value={event.occurred_at} mode="absolute" /></TableCell>
                        <TableCell>{event.from_status ? <StatusBadge kind="task" status={event.from_status} /> : "-"}</TableCell>
                        <TableCell><StatusBadge kind="task" status={event.to_status} /></TableCell>
                        <TableCell>{event.attempt}</TableCell>
                        <TableCell>{event.node_id ? nodeName(event.node_id) : "-"}</TableCell>
                        <TableCell className="text-xs text-muted-foreground">{event.reason ?? "-"}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </MetricCard>
            <MetricCard
              title="Logs"
              action={
                <Link href={`/logs?task=${task.id}`} className={buttonVariants({ variant: "ghost", size: "sm" })}>
                  <ExternalLink aria-hidden="true" /> Open in logs
                </Link>
              }
            >
              <LogViewer taskId={task.id} />
            </MetricCard>
          </>
        )}
      </QueryView>
    </>
  );
}
