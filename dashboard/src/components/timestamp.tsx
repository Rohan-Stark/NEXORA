"use client";

import { useEffect, useState } from "react";

import { formatDateTime, formatRelative } from "@/lib/format";

/** Relative time that keeps itself fresh, with the exact time in the tooltip. */
export function Timestamp({
  value,
  mode = "relative",
  empty = "-",
}: {
  value: string | null | undefined;
  mode?: "relative" | "absolute";
  empty?: string;
}) {
  const [now, setNow] = useState<number>(() => Date.now());
  useEffect(() => {
    if (mode !== "relative") return undefined;
    const timer = setInterval(() => setNow(Date.now()), 15_000);
    return () => clearInterval(timer);
  }, [mode]);

  if (!value) return <span className="text-muted-foreground">{empty}</span>;
  return (
    <time dateTime={value} title={formatDateTime(value)} suppressHydrationWarning>
      {mode === "relative" ? formatRelative(value, now) : formatDateTime(value)}
    </time>
  );
}
