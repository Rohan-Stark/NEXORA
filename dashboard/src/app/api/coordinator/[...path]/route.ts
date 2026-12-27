import { checkStateChangingRequest, errorBody, forward, isAllowed, readProxyConfig } from "@/lib/proxy";

export const dynamic = "force-dynamic";

type Context = { params: Promise<{ path: string[] }> };

async function handle(request: Request, context: Context): Promise<Response> {
  const { path } = await context.params;
  const json = { "content-type": "application/json", "cache-control": "no-store" };
  if (!isAllowed(request.method, path)) {
    return new Response(errorBody("NOT_ALLOWED", "This operation is not available through the dashboard."), {
      status: 403,
      headers: json,
    });
  }
  if (request.method === "POST" || request.method === "DELETE") {
    const refusal = checkStateChangingRequest(request, { requireJson: request.method === "POST" });
    if (refusal) return new Response(errorBody(refusal.code, refusal.message), { status: refusal.status, headers: json });
  }
  const config = readProxyConfig();
  if (!config) {
    return new Response(
      errorBody("DASHBOARD_NOT_CONFIGURED", "Set NEXORA_COORDINATOR_URL and NEXORA_OPERATOR_TOKEN for the dashboard server."),
      { status: 500, headers: json },
    );
  }
  return forward(request, path, config);
}

export const GET = handle;
export const POST = handle;
export const DELETE = handle;
