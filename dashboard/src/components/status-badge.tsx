import { Badge } from "@/components/ui/badge";
import { titleCase } from "@/lib/format";

export type StatusKind = "node" | "task" | "placement" | "health" | "level" | "check";
type Tone = "neutral" | "success" | "warning" | "danger" | "info";

const TONES: Record<StatusKind, Record<string, Tone>> = {
  node: { online: "success", busy: "info", offline: "danger" },
  task: { created: "neutral", queued: "neutral", assigned: "info", running: "info", success: "success", failed: "danger" },
  placement: { placed: "success", unschedulable: "warning" },
  health: { ok: "success", degraded: "warning", unavailable: "danger" },
  check: { ok: "success", error: "danger" },
  level: { debug: "neutral", info: "info", warning: "warning", error: "danger" },
};

const MARKS: Record<Tone, string> = { success: "●", info: "◐", warning: "▲", danger: "■", neutral: "○" };

export function toneFor(kind: StatusKind, status: string): Tone {
  return TONES[kind][status] ?? "neutral";
}

/** Colour is never the only signal: every badge also carries a text label and a distinct mark. */
export function StatusBadge({ kind, status, className }: { kind: StatusKind; status: string; className?: string }) {
  const tone = toneFor(kind, status);
  return (
    <Badge tone={tone} className={className} data-status={status}>
      <span aria-hidden="true">{MARKS[tone]}</span>
      {titleCase(status)}
    </Badge>
  );
}
