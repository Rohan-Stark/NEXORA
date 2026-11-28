"use client";

import { useEffect, useRef } from "react";

import { EmptyState } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { formatTime } from "@/lib/format";
import type { LogEntry } from "@/lib/schemas";
import { cn } from "@/lib/utils";

const STREAM_STYLE: Record<string, string> = {
  stderr: "text-destructive",
  system: "text-info",
  stdout: "",
};

export function LogsTable({ entries, query, follow = false }: { entries: LogEntry[]; query?: string; follow?: boolean }) {
  const container = useRef<HTMLDivElement>(null);
  const count = entries.length;
  useEffect(() => {
    const element = container.current;
    if (follow && element) element.scrollTop = element.scrollHeight;
  }, [follow, count]);

  if (entries.length === 0) {
    return <EmptyState title="No log lines" description="Nothing matches, or the task has not produced output yet." />;
  }
  const needle = query?.trim().toLowerCase();
  return (
    <div ref={container} role="log" aria-label="Task log lines" aria-live="off" tabIndex={0} className="max-h-[32rem] overflow-auto rounded-lg border bg-card">
      <table className="w-full text-xs">
        <caption className="sr-only">Log lines</caption>
        <thead className="sticky top-0 bg-muted text-left text-muted-foreground">
          <tr>
            <th scope="col" className="w-14 px-2 py-1 font-medium">#</th>
            <th scope="col" className="w-24 px-2 py-1 font-medium">Time</th>
            <th scope="col" className="w-24 px-2 py-1 font-medium">Level</th>
            <th scope="col" className="w-20 px-2 py-1 font-medium">Stream</th>
            <th scope="col" className="px-2 py-1 font-medium">Message</th>
          </tr>
        </thead>
        <tbody className="font-mono">
          {entries.map((entry) => (
            <tr key={entry.seq} className="border-t align-top">
              <td className="px-2 py-1 text-muted-foreground tabular-nums">{entry.seq}</td>
              <td className="whitespace-nowrap px-2 py-1 text-muted-foreground">{formatTime(entry.timestamp)}</td>
              <td className="px-2 py-1">
                <StatusBadge kind="level" status={entry.level} />
              </td>
              <td className={cn("px-2 py-1", STREAM_STYLE[entry.stream])}>{entry.stream}</td>
              <td className="whitespace-pre-wrap break-all px-2 py-1">
                {needle ? <Highlighted text={entry.message} needle={needle} /> : entry.message}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Highlighted({ text, needle }: { text: string; needle: string }) {
  const lower = text.toLowerCase();
  const parts: { text: string; hit: boolean }[] = [];
  let index = 0;
  while (index < text.length) {
    const found = lower.indexOf(needle, index);
    if (found < 0) {
      parts.push({ text: text.slice(index), hit: false });
      break;
    }
    if (found > index) parts.push({ text: text.slice(index, found), hit: false });
    parts.push({ text: text.slice(found, found + needle.length), hit: true });
    index = found + needle.length;
  }
  return (
    <>
      {parts.map((part, position) =>
        part.hit ? (
          <mark key={position} className="rounded bg-warning/30 px-0.5 text-foreground">
            {part.text}
          </mark>
        ) : (
          <span key={position}>{part.text}</span>
        ),
      )}
    </>
  );
}
