import Link from "next/link";
import { Cpu } from "lucide-react";

import { ResourceBar } from "@/components/resource-bar";
import { StatusBadge } from "@/components/status-badge";
import { Timestamp } from "@/components/timestamp";
import { Card } from "@/components/ui/card";
import { formatCores, formatMiB, percentOf } from "@/lib/format";
import type { NodeSummary } from "@/lib/schemas";

export function NodeCard({ node }: { node: NodeSummary }) {
  const metrics = node.latest_metrics;
  return (
    <Card className="p-4">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <Link href={`/nodes/${node.id}`} className="flex items-center gap-2 font-medium hover:underline">
            <Cpu aria-hidden="true" className="size-4 shrink-0" />
            <span className="truncate">{node.hostname}</span>
          </Link>
          <p className="text-xs text-muted-foreground">
            {node.os_type} · {node.cpu_cores} cores · {formatMiB(node.ram_total_mib)}
            {node.gpu_present ? ` · GPU ${node.gpu_model ?? ""}` : ""}
          </p>
        </div>
        <StatusBadge kind="node" status={node.status} />
      </div>
      <div className="mt-3 space-y-2">
        <ResourceBar label="CPU" percent={metrics?.cpu_usage_percent} />
        <ResourceBar label="Memory" percent={metrics?.ram_usage_percent} />
        <ResourceBar
          label="Reserved CPU"
          percent={percentOf(node.allocation.reserved_cpu_cores, node.cpu_cores)}
          detail={`${formatCores(node.allocation.reserved_cpu_cores)} of ${node.cpu_cores} cores`}
        />
      </div>
      <p className="mt-3 text-xs text-muted-foreground">
        {node.allocation.active_tasks} active task(s) · last seen <Timestamp value={node.last_seen_at} />
      </p>
    </Card>
  );
}
