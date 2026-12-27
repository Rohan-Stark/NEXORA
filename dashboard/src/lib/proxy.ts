/**
 * Rules for the server-side proxy. The browser only ever talks to /api/coordinator/*; the operator token
 * is added on the server. Only the operations the console needs are allowed through: everything that is
 * agent-facing (register, heartbeat, started, result, log ingestion) is refused.
 */

const READABLE_ROOTS = new Set(["health", "nodes", "tasks", "scheduler", "cluster", "invites"]);
const AGENT_ONLY_GET = new Set(["register", "heartbeat"]);

export function isAllowed(method: string, segments: string[]): boolean {
  const [root, ...rest] = segments;
  if (!root || !READABLE_ROOTS.has(root)) return false;
  if (segments.some((segment) => segment === "" || segment === "." || segment === "..")) return false;
  if (method === "GET") {
    if (root === "invites") {
      return rest.length === 0 || (rest.length === 1 && rest[0] === "devices");
    }
    return !(root === "nodes" && rest.length === 1 && AGENT_ONLY_GET.has(rest[0] ?? ""));
  }
  if (method === "POST") {
    return (
      (root === "tasks" && rest.length === 0) ||
      (root === "scheduler" && rest.length === 1 && rest[0] === "evaluate") ||
      (root === "invites" && rest.length === 0)
    );
  }
  if (method === "DELETE") {
    return root === "invites" && rest.length === 1;
  }
  return false;
}

export function isPublicInvitePath(method: string, segments: string[]): boolean {
  if (segments.some((s) => s === "" || s === "." || s === "..")) return false;
  if (method === "POST" && segments.length === 1 && segments[0] === "presence") return true;
  if (method === "GET" && segments.length === 1 && segments[0] === "pending") return true;
  if (method === "POST" && segments.length === 2 && segments[1] === "respond") return true;
  return false;
}

export function targetUrl(baseUrl: string, segments: string[], search: string): string {
  const base = baseUrl.replace(/\/+$/, "");
  const path = segments.map((segment) => encodeURIComponent(segment)).join("/");
  return `${base}/${path}${search}`;
}

export interface ProxyConfig {
  baseUrl: string;
  token: string;
}

export function readProxyConfig(env: Record<string, string | undefined> = process.env): ProxyConfig | null {
  const baseUrl = env.NEXORA_COORDINATOR_URL?.trim();
  const token = env.NEXORA_OPERATOR_TOKEN?.trim();
  if (!baseUrl || !token) return null;
  return { baseUrl, token };
}

export function errorBody(code: string, message: string): string {
  return JSON.stringify({ error: { code, message, details: [], correlation_id: "dashboard-proxy" } });
}

/**
 * The dashboard has no login, so a page on another site must not be able to make the operator's browser act through
 * it. A state-changing request must be JSON (which forces a CORS preflight the dashboard never answers) and must not
 * be marked cross-site by the browser or carry a foreign Origin.
 */
export function checkStateChangingRequest(
  request: Request,
  options: { requireJson?: boolean } = {},
): { status: number; code: string; message: string } | null {
  const { requireJson = true } = options;
  if (requireJson) {
    const contentType = request.headers.get("content-type") ?? "";
    if (!/^application\/json\s*(;|$)/i.test(contentType)) {
      return { status: 415, code: "UNSUPPORTED_MEDIA_TYPE", message: "Requests with a body must be application/json." };
    }
  }
  const site = request.headers.get("sec-fetch-site");
  if (site !== null && site !== "same-origin" && site !== "none") {
    return { status: 403, code: "CROSS_SITE_REQUEST", message: "Cross-site requests are not accepted." };
  }
  const origin = request.headers.get("origin");
  const host = request.headers.get("host");
  if (origin !== null && host !== null) {
    let originHost = "";
    try {
      originHost = new URL(origin).host;
    } catch {
      originHost = "";
    }
    if (originHost !== host) {
      return { status: 403, code: "CROSS_SITE_REQUEST", message: "Cross-site requests are not accepted." };
    }
  }
  return null;
}

const FORWARDED_REQUEST_HEADERS = ["content-type", "idempotency-key", "accept", "x-request-id"];
const FORWARDED_RESPONSE_HEADERS = ["content-type", "x-request-id", "x-correlation-id", "retry-after"];

export async function forward(
  request: Request,
  segments: string[],
  config: ProxyConfig,
  fetcher: typeof fetch = fetch,
  timeoutMs = 20_000,
): Promise<Response> {
  const url = new URL(request.url);
  const headers = new Headers({ authorization: `Bearer ${config.token}` });
  for (const name of FORWARDED_REQUEST_HEADERS) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  const hasBody = request.method !== "GET" && request.method !== "HEAD";
  try {
    const upstream = await fetcher(targetUrl(config.baseUrl, segments, url.search), {
      method: request.method,
      headers,
      body: hasBody ? await request.text() : undefined,
      cache: "no-store",
      signal: AbortSignal.timeout(timeoutMs),
    });
    const responseHeaders = new Headers();
    for (const name of FORWARDED_RESPONSE_HEADERS) {
      const value = upstream.headers.get(name);
      if (value) responseHeaders.set(name, value);
    }
    responseHeaders.set("cache-control", "no-store");
    return new Response(upstream.status === 204 ? null : await upstream.text(), {
      status: upstream.status,
      headers: responseHeaders,
    });
  } catch (error) {
    const name = typeof error === "object" && error !== null && "name" in error ? String((error as { name: unknown }).name) : "";
    const timedOut = name === "TimeoutError" || name === "AbortError";
    return new Response(
      errorBody(
        timedOut ? "COORDINATOR_TIMEOUT" : "COORDINATOR_UNREACHABLE",
        timedOut ? "The coordinator did not answer in time." : "The coordinator cannot be reached from the dashboard server.",
      ),
      { status: timedOut ? 504 : 502, headers: { "content-type": "application/json", "cache-control": "no-store" } },
    );
  }
}
