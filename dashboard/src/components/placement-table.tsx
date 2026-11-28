import Link from "next/link";

import { EmptyState } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { Timestamp } from "@/components/timestamp";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { shortId } from "@/lib/format";

export interface PlacementRow {
  id: string;
  task_id: string;
  task_name: string | null;
  node_id: string | null;
  node_hostname: string | null;
  outcome: string;
  score: number | null;
  reason: string;
  decided_at: string;
  strategy?: string;
  trigger?: string;
}

export function PlacementTable({
  placements,
  onExplain,
  showStrategy = false,
}: {
  placements: PlacementRow[];
  onExplain?: (taskId: string) => void;
  showStrategy?: boolean;
}) {
  if (placements.length === 0) {
    return <EmptyState title="No placement decisions" description="The scheduler has not decided anything yet, or nothing matches the filter." />;
  }
  return (
    <Table>
      <TableCaption>Scheduler placement decisions, newest first</TableCaption>
      <TableHeader>
        <TableRow>
          <TableHead>When</TableHead>
          <TableHead>Task</TableHead>
          <TableHead>Outcome</TableHead>
          <TableHead>Node</TableHead>
          <TableHead>Score</TableHead>
          {showStrategy ? <TableHead>Strategy</TableHead> : null}
          <TableHead>Reason</TableHead>
          {onExplain ? <TableHead className="text-right">Details</TableHead> : null}
        </TableRow>
      </TableHeader>
      <TableBody>
        {placements.map((row) => (
          <TableRow key={row.id}>
            <TableCell className="whitespace-nowrap">
              <Timestamp value={row.decided_at} />
            </TableCell>
            <TableCell>
              <Link href={`/tasks/${row.task_id}`} className="font-medium hover:underline">
                {row.task_name ?? shortId(row.task_id)}
              </Link>
            </TableCell>
            <TableCell>
              <StatusBadge kind="placement" status={row.outcome} />
              {row.trigger === "reschedule" ? <span className="ml-1 text-xs text-muted-foreground">reschedule</span> : null}
            </TableCell>
            <TableCell>
              {row.node_id ? (
                <Link href={`/nodes/${row.node_id}`} className="hover:underline">
                  {row.node_hostname ?? shortId(row.node_id)}
                </Link>
              ) : (
                <span className="text-muted-foreground">-</span>
              )}
            </TableCell>
            <TableCell className="tabular-nums">{row.score === null ? "-" : row.score.toFixed(1)}</TableCell>
            {showStrategy ? <TableCell>{row.strategy ?? "-"}</TableCell> : null}
            <TableCell className="max-w-md text-xs text-muted-foreground">{row.reason}</TableCell>
            {onExplain ? (
              <TableCell className="text-right">
                <Button variant="ghost" size="sm" onClick={() => onExplain(row.task_id)} aria-label={`Explain placement of ${row.task_name ?? row.task_id}`}>
                  Explain
                </Button>
              </TableCell>
            ) : null}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
