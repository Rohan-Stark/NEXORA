import fs from "node:fs";
import os from "node:os";
import path from "node:path";

export const dynamic = "force-dynamic";

function readRootEnv(): Record<string, string> {
  const result: Record<string, string> = {};
  const candidates = [
    path.resolve(process.cwd(), ".env"),
    path.resolve(process.cwd(), "..", ".env"),
  ];
  for (const file of candidates) {
    if (!fs.existsSync(file)) continue;
    const text = fs.readFileSync(file, "utf-8");
    for (const raw of text.split(/\r?\n/)) {
      const line = raw.trim();
      if (!line || line.startsWith("#")) continue;
      const eq = line.indexOf("=");
      if (eq <= 0) continue;
      result[line.slice(0, eq).trim()] = line.slice(eq + 1).trim();
    }
    break;
  }
  return result;
}

function reachableAddresses(): Array<{ name: string; address: string }> {
  const interfaces = os.networkInterfaces();
  const list: Array<{ name: string; address: string }> = [];
  for (const [name, entries] of Object.entries(interfaces)) {
    if (!entries) continue;
    for (const entry of entries) {
      if (entry.family === "IPv4" && !entry.internal) {
        list.push({ name, address: entry.address });
      }
    }
  }
  list.sort((a, b) => {
    const score = (item: { name: string; address: string }) => {
      if (item.name.toLowerCase().includes("wi-fi") || item.name.toLowerCase().includes("ethernet")) return 0;
      if (item.address.startsWith("100.")) return 1;
      if (item.address.startsWith("192.168.") || item.address.startsWith("10.")) return 2;
      return 3;
    };
    return score(a) - score(b);
  });
  return list;
}

export async function GET(): Promise<Response> {
  const fileEnv = readRootEnv();
  const port = Number(process.env.NEXORA_HTTP_PORT || fileEnv.NEXORA_HTTP_PORT || 8000);
  const dashboardPort = Number(process.env.PORT || 3000);
  // Never expose the master join token on an unauthenticated LAN-accessible endpoint by default.
  // Operators can opt in explicitly on trusted local setups via NEXORA_ALLOW_CONNECT_INFO_TOKEN=true.
  const exposeJoinToken = process.env.NEXORA_ALLOW_CONNECT_INFO_TOKEN === "true";
  const joinToken = exposeJoinToken
    ? process.env.NEXORA_AUTH_JOIN_TOKEN?.trim() || fileEnv.NEXORA_AUTH_JOIN_TOKEN?.trim() || null
    : null;

  const configuredCoordinator = process.env.NEXORA_COORDINATOR_URL?.trim().replace(/\/+$/, "");
  const configuredAppUrl = process.env.NEXT_PUBLIC_APP_URL?.trim().replace(/\/+$/, "");
  const isHostedCloud =
    process.env.VERCEL === "1" ||
    Boolean(configuredCoordinator && /^https:\/\//i.test(configuredCoordinator));

  const addresses = reachableAddresses();
  const urls =
    isHostedCloud && configuredCoordinator
      ? [{ name: "Cloud", url: configuredCoordinator }]
      : addresses.map((item) => ({
          name: item.name,
          url: `http://${item.address}:${port}`,
        }));
  const joinPortalUrls =
    isHostedCloud && configuredAppUrl
      ? [{ name: "Cloud", url: `${configuredAppUrl}/join` }]
      : addresses.map((item) => ({
          name: item.name,
          url: `http://${item.address}:${dashboardPort}/join`,
        }));

  return Response.json(
    {
      hostname: os.hostname(),
      httpPort: port,
      discoveryPort: 8478,
      invitePort: 8479,
      urls,
      joinPortalUrls,
      joinToken,
    },
    { headers: { "cache-control": "no-store" } },
  );
}
