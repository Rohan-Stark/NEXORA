"use client";

import { useMemo } from "react";
import { useRouter, useSearchParams } from "next/navigation";

import { LogViewer } from "@/components/log-viewer";
import { PageHeader } from "@/components/page-header";
import { EmptyState, QueryView } from "@/components/states";
import { Select } from "@/components/ui/input";
import { flattenPages, useTasks } from "@/hooks/queries";
import { shortId } from "@/lib/format";

export function LogsView() {
  const router = useRouter();
  const params = useSearchParams();
  const selected = params.get("task");
  const query = useTasks({});
  const tasks = useMemo(() => flattenPages(query.data), [query.data]);

  return (
    <>
      <PageHeader title="Logs" description="Output of a task, streamed from the agent that runs it." />
      <QueryView query={query} label="Loading tasks" rows={2}>
        {() =>
          tasks.length === 0 && !selected ? (
            <EmptyState title="No tasks yet" description="Logs appear here once a task has been submitted and has produced output." />
          ) : (
            <div className="space-y-4">
              <div className="space-y-1">
                <label htmlFor="log-task" className="text-xs text-muted-foreground">Task</label>
                <Select
                  id="log-task"
                  value={selected ?? ""}
                  onChange={(event) => router.replace(event.target.value ? `/logs?task=${event.target.value}` : "/logs")}
                  className="max-w-xl"
                >
                  <option value="">Select a task...</option>
                  {selected && !tasks.some((task) => task.id === selected) ? <option value={selected}>{shortId(selected)}</option> : null}
                  {tasks.map((task) => (
                    <option key={task.id} value={task.id}>
                      {task.name} · {task.status} · {shortId(task.id)}
                    </option>
                  ))}
                </Select>
              </div>
              {selected ? <LogViewer key={selected} taskId={selected} /> : <EmptyState title="Select a task" description="Choose a task above to read its logs." />}
            </div>
          )
        }
      </QueryView>
    </>
  );
}
