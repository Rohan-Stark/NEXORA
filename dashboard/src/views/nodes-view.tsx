"use client";

import { useState } from "react";

import { NodeCard } from "@/components/node-card";
import { NodeTable } from "@/components/node-table";
import { PageHeader } from "@/components/page-header";
import { QueryView } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { flattenPages, useNodes } from "@/hooks/queries";
import { NODE_STATUSES, OS_TYPES, type NodeStatus, type OsType } from "@/lib/schemas";
import type { NodeFilters } from "@/services/api";
import { titleCase } from "@/lib/format";

export function NodesView() {
  const [status, setStatus] = useState<NodeStatus | "">("");
  const [os, setOs] = useState<OsType | "">("");
  const [gpu, setGpu] = useState<"" | "yes" | "no">("");
  const filters: NodeFilters = {
    status: status ? [status] : undefined,
    osType: os || undefined,
    gpuPresent: gpu === "" ? undefined : gpu === "yes",
  };
  const query = useNodes(filters);
  const filtered = status !== "" || os !== "" || gpu !== "";

  return (
    <>
      <PageHeader title="Nodes" description="Machines registered with the coordinator and what they are doing." />
      <form aria-label="Node filters" className="flex flex-wrap items-end gap-3" onSubmit={(event) => event.preventDefault()}>
        <div className="space-y-1">
          <label htmlFor="node-status" className="text-xs text-muted-foreground">Status</label>
          <Select id="node-status" value={status} onChange={(event) => setStatus(event.target.value as NodeStatus | "")} className="w-36">
            <option value="">All</option>
            {NODE_STATUSES.map((value) => (
              <option key={value} value={value}>{titleCase(value)}</option>
            ))}
          </Select>
        </div>
        <div className="space-y-1">
          <label htmlFor="node-os" className="text-xs text-muted-foreground">Operating system</label>
          <Select id="node-os" value={os} onChange={(event) => setOs(event.target.value as OsType | "")} className="w-40">
            <option value="">All</option>
            {OS_TYPES.map((value) => (
              <option key={value} value={value}>{titleCase(value)}</option>
            ))}
          </Select>
        </div>
        <div className="space-y-1">
          <label htmlFor="node-gpu" className="text-xs text-muted-foreground">GPU</label>
          <Select id="node-gpu" value={gpu} onChange={(event) => setGpu(event.target.value as "" | "yes" | "no")} className="w-32">
            <option value="">Any</option>
            <option value="yes">With GPU</option>
            <option value="no">Without GPU</option>
          </Select>
        </div>
        {filtered ? (
          <Button variant="ghost" size="sm" onClick={() => { setStatus(""); setOs(""); setGpu(""); }}>
            Clear filters
          </Button>
        ) : null}
      </form>
      <QueryView query={query} label="Loading nodes" rows={6}>
        {(data) => {
          const nodes = flattenPages(data);
          return (
            <Tabs defaultValue="table">
              <div className="flex items-center justify-between gap-2">
                <TabsList aria-label="Layout">
                  <TabsTrigger value="table">Table</TabsTrigger>
                  <TabsTrigger value="cards">Cards</TabsTrigger>
                </TabsList>
                <p className="text-sm text-muted-foreground" aria-live="polite">{nodes.length} node(s){query.hasNextPage ? "+" : ""}</p>
              </div>
              <TabsContent value="table">
                <NodeTable nodes={nodes} emptyHint={filtered ? "No node matches these filters." : undefined} />
              </TabsContent>
              <TabsContent value="cards">
                {nodes.length === 0 ? (
                  <NodeTable nodes={[]} emptyHint={filtered ? "No node matches these filters." : undefined} />
                ) : (
                  <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
                    {nodes.map((node) => (
                      <NodeCard key={node.id} node={node} />
                    ))}
                  </div>
                )}
              </TabsContent>
              {query.hasNextPage ? (
                <div className="mt-4 flex justify-center">
                  <Button variant="outline" onClick={() => void query.fetchNextPage()} disabled={query.isFetchingNextPage}>
                    {query.isFetchingNextPage ? "Loading..." : "Load more"}
                  </Button>
                </div>
              ) : null}
            </Tabs>
          );
        }}
      </QueryView>
    </>
  );
}
