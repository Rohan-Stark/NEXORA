import Link from "next/link";

import { EmptyState } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { Timestamp } from "@/components/timestamp";
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatDuration, shortId } from "@/lib/format";
import type { TaskSummary } from "@/lib/schemas";

function runtimeSeconds(task: TaskSummary): number | null {
  if (!task.started_at) return null;
  const end = task.completed_at ? new Date(task.completed_at).getTime() : Date.now();
  const seconds = (end - new Date(task.started_at).getTime()) / 1000;
  return Number.isFinite(seconds) && seconds >= 0 ? seconds : null;
}

export function TaskTable({
  tasks,
  nodeNames = {},
  emptyHint,
}: {
  tasks: TaskSummary[];
  nodeNames?: Record<string, string>;
  emptyHint?: string;
}) {
  if (tasks.length === 0) {
    return <EmptyState title="No tasks" description={emptyHint ?? "No task matches. Submit one to see it here."} />;
  }
  return (
    <Table>
      <TableCaption>Tasks</TableCaption>
      <TableHeader>
        <TableRow>
          <TableHead>Task</TableHead>
          <TableHead>Status</TableHead>
          <TableHead>Priority</TableHead>
          <TableHead>Node</TableHead>
          <TableHead>Created</TableHead>
          <TableHead>Runtime</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {tasks.map((task) => (
          <TableRow key={task.id}>
            <TableCell>
              <Link href={`/tasks/${task.id}`} className="font-medium hover:underline">
                {task.name}
              </Link>
              <div className="font-mono text-xs text-muted-foreground">{shortId(task.id)}</div>
            </TableCell>
            <TableCell>
              <StatusBadge kind="task" status={task.status} />
              {task.status_reason ? <div className="mt-1 text-xs text-muted-foreground">{task.status_reason}</div> : null}
            </TableCell>
            <TableCell className="tabular-nums">{task.priority}</TableCell>
            <TableCell>
              {task.assigned_node_id ? (
                <Link href={`/nodes/${task.assigned_node_id}`} className="hover:underline">
                  {nodeNames[task.assigned_node_id] ?? shortId(task.assigned_node_id)}
                </Link>
              ) : (
                <span className="text-muted-foreground">-</span>
              )}
            </TableCell>
            <TableCell className="whitespace-nowrap">
              <Timestamp value={task.created_at} />
            </TableCell>
            <TableCell className="whitespace-nowrap tabular-nums">{formatDuration(runtimeSeconds(task))}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
