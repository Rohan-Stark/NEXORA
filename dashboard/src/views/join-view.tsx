"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Check, Copy, Laptop, Loader2, Radio, RefreshCw, ShieldCheck, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";

interface InviteItem {
  id: string;
  code: string;
  target_name: string | null;
  target_ip: string | null;
  message: string | null;
  status: "pending" | "accepted" | "declined" | "revoked" | "expired";
  expires_at: string;
  server_hostname: string;
  coordinator_url: string;
}

interface AcceptedInfo {
  invite: InviteItem;
  registration_token: string;
  coordinator_url: string;
}

function CopyLine({ command }: { command: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(command);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard API may be unavailable on plain HTTP origins.
    }
  };
  return (
    <div className="flex items-start gap-2 rounded-md border bg-muted/50 p-2">
      <pre className="flex-1 overflow-x-auto text-xs leading-relaxed">{command}</pre>
      <Button variant="ghost" size="sm" className="h-7 shrink-0 px-2 text-xs" onClick={() => void copy()}>
        {copied ? <Check className="mr-1 size-3" /> : <Copy className="mr-1 size-3" />}
        {copied ? "Copied" : "Copy"}
      </Button>
    </div>
  );
}

export function JoinView({ initialCode = "" }: { initialCode?: string }) {
  const [deviceName, setDeviceName] = useState("");
  const [announced, setAnnounced] = useState(false);
  const [invites, setInvites] = useState<InviteItem[]>([]);
  const [serverName, setServerName] = useState<string>("Nexora Server");
  const [coordinatorUrl, setCoordinatorUrl] = useState<string>("");
  const [busyCode, setBusyCode] = useState<string | null>(null);
  const [accepted, setAccepted] = useState<AcceptedInfo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [codeFilter, setCodeFilter] = useState(initialCode);
  const deviceIdRef = useRef<string>("");

  useEffect(() => {
    const key = "nexora_join_device_id";
    let stored = "";
    try {
      stored = window.sessionStorage.getItem(key) ?? "";
    } catch {
      stored = "";
    }
    if (!stored) {
      stored = `browser-${Math.random().toString(36).slice(2, 10)}`;
      try {
        window.sessionStorage.setItem(key, stored);
      } catch {
        // Ignore storage errors in private browsing.
      }
    }
    deviceIdRef.current = stored;

    try {
      const savedName = window.localStorage.getItem("nexora_join_device_name");
      if (savedName) setDeviceName(savedName);
    } catch {
      // Ignore storage errors.
    }
  }, []);

  const poll = useCallback(async () => {
    try {
      if (deviceName.trim() && deviceIdRef.current) {
        const res = await fetch("/api/join/presence", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            device_id: deviceIdRef.current,
            hostname: deviceName.trim(),
            display_name: deviceName.trim(),
            source: "browser",
          }),
          cache: "no-store",
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = (await res.json()) as {
          invites: InviteItem[];
          server_hostname: string;
          coordinator_url: string;
        };
        setServerName(data.server_hostname);
        setCoordinatorUrl(data.coordinator_url);
        setInvites(data.invites);
        setAnnounced(true);
        setError(null);
      } else {
        const params = new URLSearchParams();
        if (codeFilter.trim()) params.set("code", codeFilter.trim());
        const res = await fetch(`/api/join/pending${params.toString() ? `?${params}` : ""}`, {
          cache: "no-store",
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = (await res.json()) as { items: InviteItem[] };
        setInvites(data.items);
        if (data.items[0]) {
          setServerName(data.items[0].server_hostname);
          setCoordinatorUrl(data.items[0].coordinator_url);
        }
        setError(null);
      }
    } catch {
      setError("Cannot reach the Nexora server right now. Retrying automatically...");
    }
  }, [deviceName, codeFilter]);

  useEffect(() => {
    void poll();
    const timer = window.setInterval(() => void poll(), 2500);
    return () => window.clearInterval(timer);
  }, [poll]);

  const handleNameChange = (value: string) => {
    setDeviceName(value);
    try {
      window.localStorage.setItem("nexora_join_device_name", value);
    } catch {
      // Ignore storage errors.
    }
  };

  const respond = async (code: string, action: "accept" | "decline") => {
    setBusyCode(code);
    setError(null);
    try {
      const res = await fetch(`/api/join/${encodeURIComponent(code)}/respond`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          action,
          hostname: deviceName.trim() || "friend-laptop",
        }),
      });
      const body = (await res.json()) as AcceptedInfo & { error?: { message?: string } };
      if (!res.ok) {
        setError(body.error?.message || `Could not ${action} invite ${code}.`);
        return;
      }
      if (action === "accept" && body.registration_token) {
        setAccepted({
          invite: body.invite,
          registration_token: body.registration_token,
          coordinator_url: body.coordinator_url,
        });
      }
      void poll();
    } catch {
      setError(`Could not ${action} invite ${code}.`);
    } finally {
      setBusyCode(null);
    }
  };

  const directCoord =
    coordinatorUrl ||
    (typeof window !== "undefined" ? `http://${window.location.hostname}:8000` : "http://<server-ip>:8000");

  return (
    <div className="space-y-6">
      <div className="space-y-2">
        <h1 className="text-2xl font-semibold tracking-tight">Join {serverName}</h1>
        <p className="text-sm text-muted-foreground">
          Enter your laptop name so the server operator can see your device and send you a connect invite.
          Incoming invite requests appear here live — or run the listener in your terminal to connect automatically
          with zero copy-pasting.
        </p>
      </div>

      <Card className="space-y-4 p-4">
        <div className="flex flex-wrap items-end gap-3">
          <div className="min-w-[220px] flex-1 space-y-1">
            <label htmlFor="device-name" className="text-xs font-medium text-muted-foreground">
              Your device name
            </label>
            <Input
              id="device-name"
              placeholder="e.g. Rahul-Laptop"
              value={deviceName}
              onChange={(event) => handleNameChange(event.target.value)}
            />
          </div>
          <div className="w-40 space-y-1">
            <label htmlFor="invite-code-filter" className="text-xs font-medium text-muted-foreground">
              Invite code (optional)
            </label>
            <Input
              id="invite-code-filter"
              placeholder="NXR-XXXX"
              value={codeFilter}
              onChange={(event) => setCodeFilter(event.target.value.toUpperCase())}
            />
          </div>
          <Button variant="outline" size="sm" onClick={() => void poll()}>
            <RefreshCw className="mr-1.5 size-3.5" />
            Refresh
          </Button>
        </div>

        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <Radio className={`size-3.5 ${announced ? "text-emerald-500" : "text-amber-500"}`} />
          {announced
            ? `Visible to ${serverName} as "${deviceName.trim()}" · waiting for invites`
            : "Enter your device name above to appear in the server's waiting devices list"}
        </div>
      </Card>

      {error ? (
        <Card className="border-destructive/40 bg-destructive/5 p-3 text-xs text-destructive">{error}</Card>
      ) : null}

      {accepted ? (
        <Card className="space-y-4 border-emerald-500/40 bg-emerald-500/5 p-5">
          <div className="flex items-center gap-2 text-emerald-700 dark:text-emerald-400">
            <ShieldCheck className="size-5" />
            <h2 className="text-base font-semibold">Invite {accepted.invite.code} accepted!</h2>
          </div>
          <p className="text-sm text-muted-foreground">
            Your single-use registration ticket is ready. Run this command on your laptop to connect the Nexora agent
            and report your CPU, RAM, OS, GPU, and runtime to the server:
          </p>
          <div className="space-y-2">
            <p className="text-xs font-medium text-muted-foreground">Auto-detect engine (Windows / macOS / Linux)</p>
            <CopyLine
              command={`python scripts/join_nearby.py --coordinator ${accepted.coordinator_url} --token ${accepted.registration_token} --name ${deviceName.trim() || "friend-laptop"}`}
            />
            <p className="pt-1 text-xs font-medium text-muted-foreground">Or PowerShell directly</p>
            <CopyLine
              command={`$env:NEXORA_AGENT_COORDINATOR_URL="${accepted.coordinator_url}"; $env:NEXORA_AGENT_JOIN_TOKEN="${accepted.registration_token}"; $env:NEXORA_AGENT_EXECUTION_ENGINE="local"; python -m nexora_agent`}
            />
            <p className="pt-1 text-xs font-medium text-muted-foreground">Or Linux / macOS directly</p>
            <CopyLine
              command={`NEXORA_AGENT_COORDINATOR_URL="${accepted.coordinator_url}" NEXORA_AGENT_JOIN_TOKEN="${accepted.registration_token}" NEXORA_AGENT_EXECUTION_ENGINE="local" python -m nexora_agent`}
            />
          </div>
          <p className="text-xs text-muted-foreground">
            Once started, this laptop will immediately appear as <strong>Online</strong> on the server&apos;s Nodes page
            and receive tasks matching its hardware and load.
          </p>
        </Card>
      ) : null}

      <section className="space-y-3">
        <h2 className="text-sm font-semibold uppercase tracking-wide text-muted-foreground">
          Pending invite requests ({invites.length})
        </h2>
        {invites.length === 0 ? (
          <Card className="flex flex-col items-center justify-center gap-2 p-8 text-center">
            <Laptop className="size-8 text-muted-foreground/60" />
            <p className="text-sm font-medium">No pending invites yet</p>
            <p className="max-w-md text-xs text-muted-foreground">
              Keep this page open. As soon as the operator clicks <strong>Send invite</strong> on the Nexora server,
              the request will pop up here automatically.
            </p>
          </Card>
        ) : (
          <div className="space-y-3">
            {invites.map((invite) => (
              <Card key={invite.id} className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between">
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="rounded bg-primary/10 px-2 py-0.5 font-mono text-xs font-semibold text-primary">
                      {invite.code}
                    </span>
                    <span className="text-sm font-semibold">Invite from {invite.server_hostname}</span>
                  </div>
                  <p className="text-xs text-muted-foreground">
                    {invite.target_name ? `For: ${invite.target_name} · ` : "Open invite · "}
                    Expires {new Date(invite.expires_at).toLocaleTimeString()}
                  </p>
                  {invite.message ? <p className="text-sm">{invite.message}</p> : null}
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  <Button
                    size="sm"
                    onClick={() => void respond(invite.code, "accept")}
                    disabled={busyCode === invite.code}
                  >
                    {busyCode === invite.code ? (
                      <Loader2 className="mr-1.5 size-3.5 animate-spin" />
                    ) : (
                      <Check className="mr-1.5 size-3.5" />
                    )}
                    Accept & Connect
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => void respond(invite.code, "decline")}
                    disabled={busyCode === invite.code}
                  >
                    <X className="mr-1.5 size-3.5" />
                    Decline
                  </Button>
                </div>
              </Card>
            ))}
          </div>
        )}
      </section>

      <Card className="space-y-2 p-4">
        <h3 className="text-sm font-semibold">Prefer automatic terminal connect?</h3>
        <p className="text-xs text-muted-foreground">
          Run this once on your laptop — when the server sends an invite, your laptop pops up the request with a
          desktop notification and connects automatically after you press Enter:
        </p>
        <CopyLine
          command={`python scripts/join_nearby.py --coordinator ${directCoord}${deviceName.trim() ? ` --name ${deviceName.trim()}` : ""}`}
        />
      </Card>
    </div>
  );
}
