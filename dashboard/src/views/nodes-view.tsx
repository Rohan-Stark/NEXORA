"use client";

import { useEffect, useState } from "react";
import { Check, Copy, Plus, X } from "lucide-react";

import { NodeCard } from "@/components/node-card";
import { NodeTable } from "@/components/node-table";
import { PageHeader } from "@/components/page-header";
import { QueryView } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Select } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { flattenPages, useNodes } from "@/hooks/queries";
import { NODE_STATUSES, OS_TYPES, type NodeStatus, type OsType } from "@/lib/schemas";
import type { NodeFilters } from "@/services/api";
import { titleCase } from "@/lib/format";

interface ConnectInfo {
  hostname: string;
  httpPort: number;
  discoveryPort: number;
  urls: Array<{ name: string; url: string }>;
  joinToken: string | null;
}

function CopyCommand({ label, command }: { label: string; command: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(command);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard API unavailable outside secure contexts.
    }
  };
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between">
        <span className="text-xs font-medium text-muted-foreground">{label}</span>
        <Button variant="ghost" size="sm" className="h-6 px-2 text-xs" onClick={() => void copy()}>
          {copied ? <Check className="mr-1 size-3" /> : <Copy className="mr-1 size-3" />}
          {copied ? "Copied" : "Copy"}
        </Button>
      </div>
      <pre className="overflow-x-auto rounded-md border bg-muted/50 p-2 text-xs">{command}</pre>
    </div>
  );
}

function ConnectDevicePanel({ onClose }: { onClose: () => void }) {
  const [info, setInfo] = useState<ConnectInfo | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    fetch("/api/cluster/connect-info", { cache: "no-store" })
      .then(async (res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return (await res.json()) as ConnectInfo;
      })
      .then((data) => {
        if (active) setInfo(data);
      })
      .catch(() => {
        if (active) setError("Could not read local network addresses.");
      });
    return () => {
      active = false;
    };
  }, []);

  const primaryUrl = info?.urls[0]?.url ?? "http://<this-host-ip>:8000";
  const token = info?.joinToken ?? "<NEXORA_AUTH_JOIN_TOKEN>";

  return (
    <Card className="space-y-4 p-4">
      <div className="flex items-start justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold">Connect a nearby device</h2>
          <p className="text-xs text-muted-foreground">
            Run the Nexora agent on another Windows, macOS, or Linux machine on the same Wi-Fi/LAN or Tailscale network.
            It reports its real CPU, RAM, OS, GPU, and runtime automatically so the scheduler assigns matching tasks.
          </p>
        </div>
        <Button variant="ghost" size="icon" aria-label="Close connect panel" onClick={onClose}>
          <X className="size-4" />
        </Button>
      </div>

      {error ? <p className="text-xs text-destructive">{error}</p> : null}

      {info ? (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="font-medium text-muted-foreground">Reachable coordinator URLs:</span>
            {info.urls.length > 0 ? (
              info.urls.map((entry) => (
                <span key={`${entry.name}-${entry.url}`} className="rounded border bg-muted/40 px-2 py-0.5 font-mono">
                  {entry.name}: {entry.url}
                </span>
              ))
            ) : (
              <span className="font-mono">{primaryUrl}</span>
            )}
            <span className="rounded border bg-muted/40 px-2 py-0.5 font-mono">
              LAN auto-discovery: UDP :{info.discoveryPort}
            </span>
          </div>

          <div className="grid gap-3 md:grid-cols-1">
            <CopyCommand
              label="Auto-discover on same Wi-Fi / LAN (recommended — auto-selects Docker or local engine)"
              command={`python scripts/join_nearby.py --token ${token}`}
            />
            <CopyCommand
              label="Windows PowerShell (explicit URL)"
              command={`$env:NEXORA_AGENT_COORDINATOR_URL="${primaryUrl}"; $env:NEXORA_AGENT_JOIN_TOKEN="${token}"; python -m nexora_agent`}
            />
            <CopyCommand
              label="Linux / macOS (explicit URL)"
              command={`NEXORA_AGENT_COORDINATOR_URL="${primaryUrl}" NEXORA_AGENT_JOIN_TOKEN="${token}" python -m nexora_agent`}
            />
          </div>
        </div>
      ) : !error ? (
        <p className="text-xs text-muted-foreground">Detecting network interfaces...</p>
      ) : null}
    </Card>
  );
}

export function NodesView() {
  const [status, setStatus] = useState<NodeStatus | "">("");
  const [os, setOs] = useState<OsType | "">("");
  const [gpu, setGpu] = useState<"" | "yes" | "no">("");
  const [showConnect, setShowConnect] = useState(false);
  const filters: NodeFilters = {
    status: status ? [status] : undefined,
    osType: os || undefined,
    gpuPresent: gpu === "" ? undefined : gpu === "yes",
  };
  const query = useNodes(filters);
  const filtered = status !== "" || os !== "" || gpu !== "";

  return (
    <>
      <PageHeader
        title="Nodes"
        description="Machines registered with the coordinator and what they are doing."
        actions={
          <Button variant="outline" size="sm" onClick={() => setShowConnect((open) => !open)}>
            <Plus className="size-4" />
            Connect device
          </Button>
        }
      />
      {showConnect ? <ConnectDevicePanel onClose={() => setShowConnect(false)} /> : null}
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
