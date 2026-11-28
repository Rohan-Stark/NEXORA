import Link from "next/link";

import { StatusBadge } from "@/components/status-badge";
import { Timestamp } from "@/components/timestamp";
import { Card } from "@/components/ui/card";
import { shortId } from "@/lib/format";
import type { TaskSummary } from "@/lib/schemas";

export function TaskCard({ task }: { task: TaskSummary }) {
  return (
    <Card className="p-3">
      <div className="flex items-center justify-between gap-2">
        <Link href={`/tasks/${task.id}`} className="truncate font-medium hover:underline">
          {task.name}
        </Link>
        <StatusBadge kind="task" status={task.status} />
      </div>
      <p className="mt-1 text-xs text-muted-foreground">
        {shortId(task.id)} · priority {task.priority} · created <Timestamp value={task.created_at} />
      </p>
      {task.status_reason ? <p className="mt-1 text-xs text-muted-foreground">{task.status_reason}</p> : null}
    </Card>
  );
}
