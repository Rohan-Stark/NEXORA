import Link from "next/link";
import type { LucideIcon } from "lucide-react";

import { Card } from "@/components/ui/card";
import { cn } from "@/lib/utils";

const TONES = {
  neutral: "text-foreground",
  success: "text-success",
  warning: "text-warning",
  danger: "text-destructive",
  info: "text-info",
} as const;

export function SummaryCard({
  title,
  value,
  hint,
  icon: Icon,
  href,
  tone = "neutral",
}: {
  title: string;
  value: string | number;
  hint?: string;
  icon?: LucideIcon;
  href?: string;
  tone?: keyof typeof TONES;
}) {
  const body = (
    <Card className={cn("h-full p-4", href && "transition-colors hover:bg-accent/40")}>
      <div className="flex items-start justify-between gap-2">
        <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{title}</p>
        {Icon ? <Icon aria-hidden="true" className="size-4 text-muted-foreground" /> : null}
      </div>
      <p className={cn("mt-2 text-2xl font-semibold tabular-nums", TONES[tone])}>{value}</p>
      {hint ? <p className="mt-1 text-xs text-muted-foreground">{hint}</p> : null}
    </Card>
  );
  return href ? (
    <Link href={href} className="block rounded-lg" aria-label={`${title}: ${value}${hint ? `, ${hint}` : ""}`}>
      {body}
    </Link>
  ) : (
    body
  );
}
