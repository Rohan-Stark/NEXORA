import { describe, expect, it, vi } from "vitest";

import { checkStateChangingRequest, errorBody, forward, isAllowed, isPublicInvitePath, readProxyConfig, targetUrl } from "@/lib/proxy";

const config = { baseUrl: "http://coordinator:8000/", token: "dmo_secret" };

describe("isAllowed", () => {
  it.each([
    ["GET", ["health"]],
    ["GET", ["cluster", "summary"]],
    ["GET", ["nodes"]],
    ["GET", ["nodes", "abc"]],
    ["GET", ["tasks", "abc", "logs"]],
    ["GET", ["scheduler", "history"]],
    ["GET", ["invites"]],
    ["GET", ["invites", "devices"]],
    ["POST", ["tasks"]],
    ["POST", ["scheduler", "evaluate"]],
    ["POST", ["invites"]],
    ["DELETE", ["invites", "abc"]],
  ])("allows %s /%s", (method, segments) => {
    expect(isAllowed(method, segments)).toBe(true);
  });

  it.each([
    ["POST", ["nodes", "register"]],
    ["POST", ["nodes", "heartbeat"]],
    ["GET", ["nodes", "register"]],
    ["GET", ["nodes", "heartbeat"]],
    ["POST", ["tasks", "abc", "started"]],
    ["POST", ["tasks", "abc", "result"]],
    ["POST", ["tasks", "abc", "logs"]],
    ["POST", ["invites", "presence"]],
    ["GET", ["invites", "pending"]],
    ["POST", ["invites", "NXR-1234", "respond"]],
    ["GET", ["openapi.json"]],
    ["GET", ["docs"]],
    ["GET", []],
    ["DELETE", ["tasks"]],
    ["PUT", ["tasks", "abc"]],
    ["GET", ["tasks", "..", "admin"]],
    ["GET", ["tasks", ""]],
  ])("refuses %s /%s", (method, segments) => {
    expect(isAllowed(method, segments)).toBe(false);
  });
});

describe("proxy helpers", () => {
  it("builds the target URL with encoded segments and the query string", () => {
    expect(targetUrl("http://c:8000/", ["tasks", "a b"], "?status=failed&status=queued")).toBe(
      "http://c:8000/tasks/a%20b?status=failed&status=queued",
    );
  });

  it("reads the proxy configuration only when both values are set", () => {
    expect(readProxyConfig({ NEXORA_COORDINATOR_URL: "http://c", NEXORA_OPERATOR_TOKEN: " tok " })).toEqual({ baseUrl: "http://c", token: "tok" });
    expect(readProxyConfig({ NEXORA_COORDINATOR_URL: "http://c" })).toBeNull();
    expect(readProxyConfig({ NEXORA_OPERATOR_TOKEN: "tok" })).toBeNull();
    expect(readProxyConfig({})).toBeNull();
  });

  it("builds the error envelope the UI understands", () => {
    expect(JSON.parse(errorBody("X", "msg"))).toEqual({ error: { code: "X", message: "msg", details: [], correlation_id: "dashboard-proxy" } });
  });
});

describe("forward", () => {
  it("adds the operator token and forwards only safe headers", async () => {
    const fetcher = vi.fn(async (_url: string, _init?: RequestInit) =>
      new Response(JSON.stringify({ ok: true }), { status: 201, headers: { "content-type": "application/json", "x-secret": "leak", "x-request-id": "r1" } }),
    );
    const request = new Request("http://dash/api/coordinator/tasks?x=1", {
      method: "POST",
      body: JSON.stringify({ name: "t" }),
      headers: { "content-type": "application/json", "idempotency-key": "k1", cookie: "session=1", authorization: "Bearer browser" },
    });

    const response = await forward(request, ["tasks"], config, fetcher as unknown as typeof fetch);

    const [url, init] = fetcher.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://coordinator:8000/tasks?x=1");
    const headers = init.headers as Headers;
    expect(headers.get("authorization")).toBe("Bearer dmo_secret");
    expect(headers.get("idempotency-key")).toBe("k1");
    expect(headers.get("cookie")).toBeNull();
    expect(init.body).toBe(JSON.stringify({ name: "t" }));
    expect(response.status).toBe(201);
    expect(response.headers.get("x-request-id")).toBe("r1");
    expect(response.headers.get("x-secret")).toBeNull();
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(await response.json()).toEqual({ ok: true });
  });

  it("does not send a body for GET and passes upstream errors through", async () => {
    const fetcher = vi.fn(async (_url: string, _init?: RequestInit) => new Response(errorBody("NOT_FOUND", "gone"), { status: 404 }));
    const response = await forward(new Request("http://dash/x"), ["tasks", "1"], config, fetcher as unknown as typeof fetch);
    expect((fetcher.mock.calls[0]?.[1] as RequestInit).body).toBeUndefined();
    expect(response.status).toBe(404);
  });

  it("returns 502 when the coordinator cannot be reached", async () => {
    const fetcher = vi.fn(async () => {
      throw new TypeError("fetch failed");
    });
    const response = await forward(new Request("http://dash/x"), ["health"], config, fetcher as unknown as typeof fetch);
    expect(response.status).toBe(502);
    expect((await response.json()).error.code).toBe("COORDINATOR_UNREACHABLE");
  });

  it("returns 504 when the coordinator times out", async () => {
    const fetcher = vi.fn(async () => {
      throw new DOMException("timed out", "TimeoutError");
    });
    const response = await forward(new Request("http://dash/x"), ["health"], config, fetcher as unknown as typeof fetch);
    expect(response.status).toBe(504);
    expect((await response.json()).error.code).toBe("COORDINATOR_TIMEOUT");
  });

  it("passes a 204 through without a body", async () => {
    const fetcher = vi.fn(async () => new Response(null, { status: 204 }));
    const response = await forward(new Request("http://dash/x"), ["health"], config, fetcher as unknown as typeof fetch);
    expect(response.status).toBe(204);
  });
});

describe("checkStateChangingRequest", () => {
  const post = (headers: Record<string, string>) => new Request("http://dash.local/api/coordinator/tasks", { method: "POST", body: "{}", headers });

  it("accepts a same-origin JSON request", () => {
    expect(checkStateChangingRequest(post({ "content-type": "application/json", host: "dash.local", origin: "http://dash.local", "sec-fetch-site": "same-origin" }))).toBeNull();
    expect(checkStateChangingRequest(post({ "content-type": "application/json; charset=utf-8" }))).toBeNull();
  });

  it("accepts a request without browser headers (a script or curl)", () => {
    expect(checkStateChangingRequest(post({ "content-type": "application/json" }))).toBeNull();
  });

  it.each(["text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x", ""])("refuses content type %j", (contentType) => {
    const headers: Record<string, string> = contentType ? { "content-type": contentType } : {};
    expect(checkStateChangingRequest(post(headers))?.status).toBe(415);
  });

  it("refuses requests the browser marks cross-site or same-site", () => {
    expect(checkStateChangingRequest(post({ "content-type": "application/json", "sec-fetch-site": "cross-site" }))?.code).toBe("CROSS_SITE_REQUEST");
    expect(checkStateChangingRequest(post({ "content-type": "application/json", "sec-fetch-site": "same-site" }))?.status).toBe(403);
  });

  it("refuses a foreign or unparsable Origin", () => {
    expect(checkStateChangingRequest(post({ "content-type": "application/json", host: "dash.local", origin: "https://evil.example" }))?.status).toBe(403);
    expect(checkStateChangingRequest(post({ "content-type": "application/json", host: "dash.local", origin: "null" }))?.status).toBe(403);
  });

  it("allows bodyless DELETE when requireJson is false, still enforcing same-origin", () => {
    const del = (headers: Record<string, string>) => new Request("http://dash.local/api/coordinator/invites/1", { method: "DELETE", headers });
    expect(checkStateChangingRequest(del({}), { requireJson: false })).toBeNull();
    expect(checkStateChangingRequest(del({ "sec-fetch-site": "same-origin" }), { requireJson: false })).toBeNull();
    expect(checkStateChangingRequest(del({ "sec-fetch-site": "cross-site" }), { requireJson: false })?.status).toBe(403);
    expect(checkStateChangingRequest(del({ host: "dash.local", origin: "https://evil.example" }), { requireJson: false })?.status).toBe(403);
  });
});

describe("isPublicInvitePath", () => {
  it.each([
    ["POST", ["presence"]],
    ["GET", ["pending"]],
    ["POST", ["NXR-1234", "respond"]],
  ])("allows %s /invites/%s", (method, segments) => {
    expect(isPublicInvitePath(method, segments)).toBe(true);
  });

  it.each([
    ["GET", ["presence"]],
    ["POST", ["pending"]],
    ["GET", ["NXR-1234", "respond"]],
    ["GET", []],
    ["GET", ["devices"]],
    ["POST", []],
    ["DELETE", ["id-1"]],
    ["POST", ["..", "respond"]],
    ["GET", [""]],
  ])("refuses %s /invites/%s", (method, segments) => {
    expect(isPublicInvitePath(method, segments)).toBe(false);
  });
});