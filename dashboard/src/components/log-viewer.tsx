"use client";

import { useMemo, useState } from "react";

import { LogsTable } from "@/components/logs-table";
import { QueryView } from "@/components/states";
import { Input, Select } from "@/components/ui/input";
import { useTaskLogs } from "@/hooks/queries";
import { titleCase } from "@/lib/format";
import { LOG_LEVELS, LOG_STREAMS, type LogEntry, type LogLevel, type LogStream } from "@/lib/schemas";

export function filterLogs(entries: LogEntry[], level: LogLevel | "", stream: LogStream | "", search: string): LogEntry[] {
  const needle = search.trim().toLowerCase();
  return entries.filter(
    (entry) =>
      (level === "" || entry.level === level) &&
      (stream === "" || entry.stream === stream) &&
      (needle === "" || entry.message.toLowerCase().includes(needle)),
  );
}

/** Live-tailing log viewer for one task, with level, stream and text filters. */
export function LogViewer({ taskId }: { taskId: string }) {
  const query = useTaskLogs(taskId);
  const [level, setLevel] = useState<LogLevel | "">("");
  const [stream, setStream] = useState<LogStream | "">("");
  const [search, setSearch] = useState("");
  const [follow, setFollow] = useState(true);
  const entries = query.data?.entries;
  const shown = useMemo(() => filterLogs(entries ?? [], level, stream, search), [entries, level, stream, search]);

  return (
    <div className="space-y-3">
      <form aria-label="Log filters" className="flex flex-wrap items-end gap-3" onSubmit={(event) => event.preventDefault()}>
        <div className="space-y-1">
          <label htmlFor="log-level" className="text-xs text-muted-foreground">Level</label>
          <Select id="log-level" value={level} onChange={(event) => setLevel(event.target.value as LogLevel | "")} className="w-32">
            <option value="">All</option>
            {LOG_LEVELS.map((value) => (
              <option key={value} value={value}>{titleCase(value)}</option>
            ))}
          </Select>
        </div>
        <div className="space-y-1">
          <label htmlFor="log-stream" className="text-xs text-muted-foreground">Stream</label>
          <Select id="log-stream" value={stream} onChange={(event) => setStream(event.target.value as LogStream | "")} className="w-32">
            <option value="">All</option>
            {LOG_STREAMS.map((value) => (
              <option key={value} value={value}>{value}</option>
            ))}
          </Select>
        </div>
        <div className="space-y-1">
          <label htmlFor="log-search" className="text-xs text-muted-foreground">Search</label>
          <Input id="log-search" value={search} onChange={(event) => setSearch(event.target.value)} className="w-56" placeholder="text in message" />
        </div>
        <label className="flex items-center gap-2 pb-2 text-sm">
          <input type="checkbox" checked={follow} onChange={(event) => setFollow(event.target.checked)} />
          Follow new output
        </label>
      </form>
      <QueryView query={query} label="Loading logs" rows={5}>
        {(data) => (
          <>
            <p className="text-xs text-muted-foreground" aria-live="polite">
              Attempt {data.attempt} · showing {shown.length} of {data.entries.length} line(s)
              {data.complete ? " · stream complete" : " · live"}
              {data.truncated ? " · older output was truncated by the coordinator" : ""}
            </p>
            <LogsTable entries={shown} query={search} follow={follow} />
          </>
        )}
      </QueryView>
    </div>
  );
}
