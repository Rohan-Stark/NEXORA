"use client";

import { useDeferredValue, useState } from "react";
import Link from "next/link";
import { Plus } from "lucide-react";

import { PageHeader } from "@/components/page-header";
import { QueryView } from "@/components/states";
import { TaskTable } from "@/components/task-table";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input, Select } from "@/components/ui/input";
import { flattenPages, useNodes, useTasks } from "@/hooks/queries";
import { titleCase } from "@/lib/format";
import { TASK_STATUSES, type TaskStatus } from "@/lib/schemas";

export function TasksView() {
  const [status, setStatus] = useState<TaskStatus | "">("");
  const [name, setName] = useState("");
  const deferredName = useDeferredValue(name.trim());
  const filters = { status: status ? [status] : undefined, name: deferredName || undefined };
  const query = useTasks(filters);
  const nodesQuery = useNodes();
  const nodeNames = Object.fromEntries(flattenPages(nodesQuery.data).map((node) => [node.id, node.hostname]));
  const filtered = status !== "" || name !== "";

  return (
    <>
      <PageHeader
        title="Tasks"
        description="Everything submitted to the cluster."
        actions={
          <Link href="/tasks/new" className={buttonVariants()}>
            <Plus aria-hidden="true" /> New task
          </Link>
        }
      />
      <form aria-label="Task filters" className="flex flex-wrap items-end gap-3" onSubmit={(event) => event.preventDefault()}>
        <div className="space-y-1">
          <label htmlFor="task-status" className="text-xs text-muted-foreground">Status</label>
          <Select id="task-status" value={status} onChange={(event) => setStatus(event.target.value as TaskStatus | "")} className="w-40">
            <option value="">All</option>
            {TASK_STATUSES.map((value) => (
              <option key={value} value={value}>{titleCase(value)}</option>
            ))}
          </Select>
        </div>
        <div className="space-y-1">
          <label htmlFor="task-name" className="text-xs text-muted-foreground">Name (exact match)</label>
          <Input id="task-name" value={name} maxLength={128} onChange={(event) => setName(event.target.value)} className="w-56" placeholder="e.g. nightly-build" />
        </div>
        {filtered ? (
          <Button variant="ghost" size="sm" onClick={() => { setStatus(""); setName(""); }}>
            Clear filters
          </Button>
        ) : null}
      </form>
      <QueryView query={query} label="Loading tasks" rows={8}>
        {(data) => {
          const tasks = flattenPages(data);
          return (
            <>
              <p className="text-sm text-muted-foreground" aria-live="polite">
                {tasks.length} task(s){query.hasNextPage ? "+" : ""}
              </p>
              <TaskTable
                tasks={tasks}
                nodeNames={nodeNames}
                emptyHint={filtered ? "No task matches these filters." : "No task has been submitted yet. Use New task to submit one."}
              />
              {query.hasNextPage ? (
                <div className="flex justify-center">
                  <Button variant="outline" onClick={() => void query.fetchNextPage()} disabled={query.isFetchingNextPage}>
                    {query.isFetchingNextPage ? "Loading..." : "Load more"}
                  </Button>
                </div>
              ) : null}
            </>
          );
        }}
      </QueryView>
    </>
  );
}
