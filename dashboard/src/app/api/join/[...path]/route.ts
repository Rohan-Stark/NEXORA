import { checkStateChangingRequest, errorBody, isPublicInvitePath, readProxyConfig } from "@/lib/proxy";

export const dynamic = "force-dynamic";

type Context = { params: Promise<{ path: string[] }> };

async function handle(request: Request, context: Context): Promise<Response> {
  const { path } = await context.params;
  const json = { "content-type": "application/json", "cache-control": "no-store" };
  if (!isPublicInvitePath(request.method, path)) {
    return new Response(errorBody("NOT_ALLOWED", "This endpoint is not available on the join portal."), {
      status: 403,
      headers: json,
    });
  }
  if (request.method === "POST") {
    const refusal = checkStateChangingRequest(request);
    if (refusal) {
      return new Response(errorBody(refusal.code, refusal.message), { status: refusal.status, headers: json });
    }
  }
  const config = readProxyConfig();
  const baseUrl = (config?.baseUrl || process.env.NEXORA_COORDINATOR_URL || "http://127.0.0.1:8000").replace(/\/+$/, "");
  const url = new URL(request.url);
  const encoded = path.map((s) => encodeURIComponent(s)).join("/");
  const target = `${baseUrl}/invites/${encoded}${url.search}`;
  const headers = new Headers({ Accept: "application/json" });
  const contentType = request.headers.get("content-type");
  if (contentType) headers.set("content-type", contentType);
  const forwardedFor = request.headers.get("x-forwarded-for");
  if (forwardedFor) headers.set("x-forwarded-for", forwardedFor);

  const hasBody = request.method !== "GET" && request.method !== "HEAD";
  try {
    const upstream = await fetch(target, {
      method: request.method,
      headers,
      body: hasBody ? await request.text() : undefined,
      cache: "no-store",
      signal: AbortSignal.timeout(15_000),
    });
    return new Response(upstream.status === 204 ? null : await upstream.text(), {
      status: upstream.status,
      headers: json,
    });
  } catch {
    return new Response(
      errorBody("COORDINATOR_UNREACHABLE", "The coordinator cannot be reached from the dashboard server."),
      { status: 502, headers: json },
    );
  }
}

export const GET = handle;
export const POST = handle;
