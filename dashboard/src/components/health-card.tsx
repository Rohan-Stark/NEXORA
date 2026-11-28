import type { ReactNode } from "react";

import { StatusBadge, type StatusKind } from "@/components/status-badge";
import { Card } from "@/components/ui/card";

/** One health signal: what is checked, its state, and what it means. */
export function HealthCard({
  title,
  status,
  kind = "health",
  detail,
  children,
}: {
  title: string;
  status: string;
  kind?: StatusKind;
  detail?: string;
  children?: ReactNode;
}) {
  return (
    <Card className="p-4" role="group" aria-label={`${title}: ${status}`}>
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">{title}</h3>
        <StatusBadge kind={kind} status={status} />
      </div>
      {detail ? <p className="mt-2 text-xs text-muted-foreground">{detail}</p> : null}
      {children}
    </Card>
  );
}
