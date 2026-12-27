"use client";

import { useCallback, useEffect, useState } from "react";
import { Check, Copy, Laptop, Plus, Send, Trash2, X } from "lucide-react";

import { NodeCard } from "@/components/node-card";
import { NodeTable } from "@/components/node-table";
import { PageHeader } from "@/components/page-header";
import { QueryView } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, Select } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { flattenPages, useNodes } from "@/hooks/queries";
import { titleCase } from "@/lib/format";
import { NODE_STATUSES, OS_TYPES, type NodeStatus, type OsType } from "@/lib/schemas";
import type { NodeFilters } from "@/services/api";

interface ConnectInfo {
  hostname: string;
  httpPort: number;
  discoveryPort: number;
  invitePort?: number;
  urls: Array<{ name: string; url: string }>;
  joinPortalUrls?: Array<{ name: string; url: string }>;
  joinToken: string | null;
}

interface NearbyDevice {
  device_id: string;
  hostname: string;
  display_name: string;
  ip_address: string;
  source: "listener" | "browser";
  os_type: string | null;
  cpu_cores: number | null;
  ram_total_mib: number | null;
  gpu_model: string | null;
  docker_available: boolean | null;
  last_seen_at: string;
}

interface InviteRecord {
  id: string;
  code: string;
  target_name: string | null;
  target_ip: string | null;
  message: string | null;
  status: "pending" | "accepted" | "declined" | "revoked" | "expired";
  accepted_node_id: string | null;
  accepted_by_hostname: string | null;
  token_consumed: boolean;
  created_at: string;
  expires_at: string;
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

function inviteBadgeClass(invite: InviteRecord): string {
  if (invite.token_consumed && invite.accepted_node_id) {
    return "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400";
  }
  switch (invite.status) {
    case "pending":
      return "bg-amber-500/15 text-amber-700 dark:text-amber-400";
    case "accepted":
      return "bg-blue-500/15 text-blue-700 dark:text-blue-400";
    case "declined":
    case "revoked":
      return "bg-rose-500/15 text-rose-700 dark:text-rose-400";
    default:
      return "bg-muted text-muted-foreground";
  }
}

function inviteLabel(invite: InviteRecord): string {
  if (invite.token_consumed && invite.accepted_node_id) return "Connected";
  return titleCase(invite.status);
}

function ConnectDevicePanel({ onClose }: { onClose: () => void }) {
  const [info, setInfo] = useState<ConnectInfo | null>(null);
  const [devices, setDevices] = useState<NearbyDevice[]>([]);
  const [invites, setInvites] = useState<InviteRecord[]>([]);
  const [targetName, setTargetName] = useState("");
  const [targetIp, setTargetIp] = useState("");
  const [message, setMessage] = useState("Join our Nexora cluster!");
  const [ttlMinutes, setTtlMinutes] = useState("15");
  const [sending, setSending] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copiedCode, setCopiedCode] = useState<string | null>(null);

  const loadLive = useCallback(async () => {
    try {
      const [devRes, invRes] = await Promise.all([
        fetch("/api/coordinator/invites/devices", { cache: "no-store" }),
        fetch("/api/coordinator/invites", { cache: "no-store" }),
      ]);
      if (devRes.ok) {
        const data = (await devRes.json()) as { items: NearbyDevice[] };
        setDevices(data.items);
      }
      if (invRes.ok) {
        const data = (await invRes.json()) as { items: InviteRecord[] };
        setInvites(data.items);
      }
    } catch {
      // Non-fatal background refresh error.
    }
  }, []);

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
    void loadLive();
    const timer = window.setInterval(() => void loadLive(), 3000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [loadLive]);

  const sendInvite = async (preset?: { name?: string; ip?: string }) => {
    setSending(true);
    setError(null);
    setFeedback(null);
    try {
      const payload = {
        target_name: (preset?.name ?? targetName).trim() || null,
        target_ip: (preset?.ip ?? targetIp).trim() || null,
        message: message.trim() || null,
        ttl_minutes: Number(ttlMinutes) || 15,
      };
      const res = await fetch("/api/coordinator/invites", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(payload),
      });
      const body = (await res.json()) as InviteRecord & { error?: { message?: string } };
      if (!res.ok) {
        setError(body.error?.message || `Failed to send invite (HTTP ${res.status}).`);
        return;
      }
      setFeedback(
        `Invite ${body.code} sent${body.target_name ? ` to ${body.target_name}` : " to nearby devices"}!`,
      );
      if (!preset) {
        setTargetName("");
        setTargetIp("");
      }
      void loadLive();
    } catch {
      setError("Could not reach the coordinator to send the invite.");
    } finally {
      setSending(false);
    }
  };

  const revokeInvite = async (id: string) => {
    try {
      const res = await fetch(`/api/coordinator/invites/${encodeURIComponent(id)}`, { method: "DELETE" });
      if (!res.ok) {
        setError(`Could not revoke invite (HTTP ${res.status}).`);
        return;
      }
      setError(null);
      void loadLive();
    } catch {
      setError("Could not revoke invite.");
    }
  };

  const copyLink = async (code: string) => {
    const portalBase =
      info?.joinPortalUrls?.[0]?.url ??
      (typeof window !== "undefined" ? `${window.location.origin}/join` : "http://<server-ip>:3000/join");
    try {
      await navigator.clipboard.writeText(`${portalBase}?code=${encodeURIComponent(code)}`);
      setCopiedCode(code);
      setTimeout(() => setCopiedCode(null), 1800);
    } catch {
      // Clipboard unavailable outside secure contexts.
    }
  };

  const primaryUrl = info?.urls[0]?.url ?? "http://<this-host-ip>:8000";
  const joinPortalUrl = info?.joinPortalUrls?.[0]?.url ?? "http://<this-host-ip>:3000/join";
  const token = info?.joinToken ?? "<NEXORA_AUTH_JOIN_TOKEN>";

  return (
    <Card className="space-y-5 p-4">
      <div className="flex items-start justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold">Connect a device (Send Invite)</h2>
          <p className="text-xs text-muted-foreground">
            Send a live connect invite from this server. When your friend opens their laptop (running the invite
            listener or opening <span className="font-mono">{joinPortalUrl}</span>), they immediately see your invite
            request and connect with a single-use ticket — no master token shared.
          </p>
        </div>
        <Button variant="ghost" size="icon" aria-label="Close connect panel" onClick={onClose}>
          <X className="size-4" />
        </Button>
      </div>

      {error ? <p className="text-xs text-destructive">{error}</p> : null}
      {feedback ? (
        <p className="rounded-md border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-700 dark:text-emerald-400">
          {feedback}
        </p>
      ) : null}

      <div className="space-y-2">
        <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
          Nearby waiting devices ({devices.length})
        </h3>
        {devices.length === 0 ? (
          <div className="flex items-center gap-2 rounded-md border border-dashed p-3 text-xs text-muted-foreground">
            <Laptop className="size-4 shrink-0" />
            <span>
              No devices are waiting right now. Have your friend run{" "}
              <code className="rounded bg-muted px-1">python scripts/join_nearby.py</code> or open{" "}
              <code className="rounded bg-muted px-1">{joinPortalUrl}</code> — or send an open invite below.
            </span>
          </div>
        ) : (
          <div className="grid gap-2 md:grid-cols-2">
            {devices.map((device) => (
              <div
                key={device.device_id}
                className="flex items-center justify-between gap-2 rounded-md border bg-muted/20 p-2.5 text-xs"
              >
                <div className="min-w-0">
                  <p className="truncate font-semibold">{device.display_name}</p>
                  <p className="truncate text-muted-foreground">
                    {device.ip_address} · {device.source}
                    {device.os_type ? ` · ${device.os_type}` : ""}
                    {device.cpu_cores ? ` · ${device.cpu_cores}c` : ""}
                    {device.ram_total_mib ? ` · ${Math.round(device.ram_total_mib / 1024)} GiB` : ""}
                    {device.gpu_model ? ` · ${device.gpu_model}` : ""}
                  </p>
                </div>
                <Button
                  size="sm"
                  className="h-7 shrink-0 text-xs"
                  disabled={sending}
                  onClick={() => void sendInvite({ name: device.display_name, ip: device.ip_address })}
                >
                  <Send className="mr-1 size-3" />
                  Send Invite
                </Button>
              </div>
            ))}
          </div>
        )}
      </div>

      <form
        className="grid gap-2 sm:grid-cols-12 sm:items-end"
        onSubmit={(event) => {
          event.preventDefault();
          void sendInvite();
        }}
      >
        <div className="space-y-1 sm:col-span-3">
          <label htmlFor="invite-target-name" className="text-xs text-muted-foreground">
            Friend / device name (optional)
          </label>
          <Input
            id="invite-target-name"
            placeholder="All nearby devices"
            value={targetName}
            onChange={(event) => setTargetName(event.target.value)}
          />
        </div>
        <div className="space-y-1 sm:col-span-2">
          <label htmlFor="invite-target-ip" className="text-xs text-muted-foreground">
            Target IP (optional)
          </label>
          <Input
            id="invite-target-ip"
            placeholder="192.168.1.x"
            value={targetIp}
            onChange={(event) => setTargetIp(event.target.value)}
          />
        </div>
        <div className="space-y-1 sm:col-span-4">
          <label htmlFor="invite-message" className="text-xs text-muted-foreground">
            Invite message
          </label>
          <Input
            id="invite-message"
            value={message}
            onChange={(event) => setMessage(event.target.value)}
          />
        </div>
        <div className="space-y-1 sm:col-span-1">
          <label htmlFor="invite-ttl" className="text-xs text-muted-foreground">
            Mins
          </label>
          <Select id="invite-ttl" value={ttlMinutes} onChange={(event) => setTtlMinutes(event.target.value)}>
            <option value="5">5</option>
            <option value="15">15</option>
            <option value="30">30</option>
            <option value="60">60</option>
          </Select>
        </div>
        <div className="sm:col-span-2">
          <Button type="submit" size="sm" className="w-full" disabled={sending}>
            <Send className="mr-1.5 size-3.5" />
            {sending ? "Sending..." : "Send Invite"}
          </Button>
        </div>
      </form>

      {invites.length > 0 ? (
        <div className="space-y-2">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            Sent invites ({invites.length})
          </h3>
          <div className="overflow-x-auto rounded-md border">
            <table className="w-full text-left text-xs">
              <thead className="border-b bg-muted/40 text-muted-foreground">
                <tr>
                  <th className="px-3 py-2 font-medium">Code</th>
                  <th className="px-3 py-2 font-medium">Target</th>
                  <th className="px-3 py-2 font-medium">Status</th>
                  <th className="px-3 py-2 font-medium">Expires</th>
                  <th className="px-3 py-2 text-right font-medium">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {invites.slice(0, 10).map((invite) => (
                  <tr key={invite.id}>
                    <td className="px-3 py-2 font-mono font-semibold">{invite.code}</td>
                    <td className="px-3 py-2">
                      {invite.accepted_by_hostname
                        ? invite.accepted_by_hostname
                        : invite.target_name || invite.target_ip || "Anyone nearby"}
                    </td>
                    <td className="px-3 py-2">
                      <span className={`inline-block rounded-full px-2 py-0.5 font-medium ${inviteBadgeClass(invite)}`}>
                        {inviteLabel(invite)}
                      </span>
                    </td>
                    <td className="px-3 py-2 text-muted-foreground">
                      {new Date(invite.expires_at).toLocaleTimeString()}
                    </td>
                    <td className="px-3 py-2 text-right">
                      <div className="inline-flex items-center gap-1">
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-6 px-2 text-xs"
                          onClick={() => void copyLink(invite.code)}
                        >
                          {copiedCode === invite.code ? (
                            <Check className="mr-1 size-3" />
                          ) : (
                            <Copy className="mr-1 size-3" />
                          )}
                          {copiedCode === invite.code ? "Copied" : "Link"}
                        </Button>
                        {invite.status === "pending" ? (
                          <Button
                            variant="ghost"
                            size="sm"
                            className="h-6 px-2 text-xs text-destructive hover:text-destructive"
                            onClick={() => void revokeInvite(invite.id)}
                          >
                            <Trash2 className="mr-1 size-3" />
                            Revoke
                          </Button>
                        ) : null}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      <details className="rounded-md border bg-muted/20 p-3">
        <summary className="cursor-pointer text-xs font-medium text-muted-foreground">
          Manual CLI commands & network info (advanced)
        </summary>
        {info ? (
          <div className="mt-3 space-y-3">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="font-medium text-muted-foreground">Coordinator URLs:</span>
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
                Discovery UDP :{info.discoveryPort} · Invite push UDP :{info.invitePort ?? 8479}
              </span>
            </div>
            <CopyCommand
              label="Friend listener (auto-discovers server & pops up invite requests)"
              command={`python scripts/join_nearby.py`}
            />
            <CopyCommand
              label="Join portal URL (open in friend's browser)"
              command={joinPortalUrl}
            />
            <CopyCommand
              label="Direct join with master token (bypass invite)"
              command={`python scripts/join_nearby.py --token ${token}`}
            />
          </div>
        ) : (
          <p className="mt-2 text-xs text-muted-foreground">Detecting network interfaces...</p>
        )}
      </details>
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
