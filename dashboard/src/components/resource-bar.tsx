import { formatPercent } from "@/lib/format";
import { cn } from "@/lib/utils";

export function levelFor(percent: number): "ok" | "warn" | "critical" {
  if (percent >= 90) return "critical";
  if (percent >= 75) return "warn";
  return "ok";
}

const FILL = { ok: "bg-primary", warn: "bg-warning", critical: "bg-destructive" } as const;

export function ResourceBar({
  label,
  percent,
  detail,
  className,
}: {
  label: string;
  percent: number | null | undefined;
  detail?: string;
  className?: string;
}) {
  const known = percent !== null && percent !== undefined && !Number.isNaN(percent);
  const value = known ? Math.min(100, Math.max(0, percent)) : 0;
  return (
    <div className={cn("space-y-1", className)}>
      <div className="flex items-baseline justify-between gap-2 text-xs">
        <span className="font-medium">{label}</span>
        <span className="text-muted-foreground">
          {known ? formatPercent(value, 0) : "no data"}
          {detail ? ` · ${detail}` : ""}
        </span>
      </div>
      <div
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={known ? Math.round(value) : undefined}
        aria-valuetext={known ? `${Math.round(value)} percent` : "no data"}
        className="h-2 w-full overflow-hidden rounded-full bg-muted"
      >
        <div className={cn("h-full rounded-full transition-all", FILL[levelFor(value)])} style={{ width: `${value}%` }} />
      </div>
    </div>
  );
}
