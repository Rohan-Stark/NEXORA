import Link from "next/link";

import { EmptyState } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { Timestamp } from "@/components/timestamp";
import { ResourceBar } from "@/components/resource-bar";
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatCores, formatMiB, percentOf } from "@/lib/format";
import type { NodeSummary } from "@/lib/schemas";

export function NodeTable({ nodes, emptyHint }: { nodes: NodeSummary[]; emptyHint?: string }) {
  if (nodes.length === 0) {
    return <EmptyState title="No nodes" description={emptyHint ?? "No node has registered with the coordinator yet. Start an agent to see it here."} />;
  }
  return (
    <Table>
      <TableCaption>Nodes registered with the coordinator</TableCaption>
      <TableHeader>
        <TableRow>
          <TableHead>Node</TableHead>
          <TableHead>Status</TableHead>
          <TableHead>OS</TableHead>
          <TableHead className="min-w-36">CPU</TableHead>
          <TableHead className="min-w-36">Memory</TableHead>
          <TableHead>Reserved</TableHead>
          <TableHead>GPU</TableHead>
          <TableHead>Last seen</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {nodes.map((node) => (
          <TableRow key={node.id}>
            <TableCell>
              <Link href={`/nodes/${node.id}`} className="font-medium hover:underline">
                {node.hostname}
              </Link>
              <div className="text-xs text-muted-foreground">{node.ip_address}</div>
            </TableCell>
            <TableCell>
              <StatusBadge kind="node" status={node.status} />
            </TableCell>
            <TableCell>{node.os_type}</TableCell>
            <TableCell>
              <ResourceBar label={`CPU of ${node.hostname}`} percent={node.latest_metrics?.cpu_usage_percent} detail={`${node.cpu_cores} cores`} />
            </TableCell>
            <TableCell>
              <ResourceBar label={`Memory of ${node.hostname}`} percent={node.latest_metrics?.ram_usage_percent} detail={formatMiB(node.ram_total_mib)} />
            </TableCell>
            <TableCell className="whitespace-nowrap text-xs">
              {formatCores(node.allocation.reserved_cpu_cores)} / {node.cpu_cores} cores ({Math.round(percentOf(node.allocation.reserved_cpu_cores, node.cpu_cores))}%)
              <div className="text-muted-foreground">{node.allocation.active_tasks} active</div>
            </TableCell>
            <TableCell>{node.gpu_present ? (node.gpu_model ?? "yes") : "-"}</TableCell>
            <TableCell className="whitespace-nowrap">
              <Timestamp value={node.last_seen_at} />
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
