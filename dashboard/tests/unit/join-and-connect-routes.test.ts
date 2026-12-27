import { afterEach, describe, expect, it, vi } from "vitest";

import { GET as getConnectInfo } from "@/app/api/cluster/connect-info/route";
import { GET as joinGet, POST as joinPost } from "@/app/api/join/[...path]/route";

const ctx = (path: string[]) => ({ params: Promise.resolve({ path }) });

describe("/api/join/[...path]", () => {
  const originalEnv = { ...process.env };

  afterEach(() => {
    process.env = { ...originalEnv };
    vi.unstubAllGlobals();
  });

  it("refuses non-public invite routes with 403", async () => {
    for (const [handler, method, path] of [
      [joinGet, "GET", []],
      [joinGet, "GET", ["devices"]],
      [joinPost, "POST", []],
      [joinGet, "GET", ["presence"]],
      [joinPost, "POST", ["pending"]],
      [joinGet, "GET", ["NXR-1", "respond"]],
      [joinPost, "POST", ["..", "respond"]],
    ] as const) {
      const req = new Request(`http://localhost:3000/api/join/${path.join("/")}`, {
        method,
        headers: method === "POST" ? { "content-type": "application/json" } : undefined,
        body: method === "POST" ? "{}" : undefined,
      });
      const res = await handler(req, ctx([...path]));
      expect(res.status, `${method} /${path.join("/")}`).toBe(403);
      expect((await res.json()).error.code).toBe("NOT_ALLOWED");
    }
  });

  it("refuses cross-site or non-JSON POST requests before calling coordinator", async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);

    const plain = await joinPost(
      new Request("http://localhost:3000/api/join/presence", {
        method: "POST",
        headers: { "content-type": "text/plain" },
        body: "{}",
      }),
      ctx(["presence"]),
    );
    expect(plain.status).toBe(415);

    const crossSite = await joinPost(
      new Request("http://localhost:3000/api/join/presence", {
        method: "POST",
        headers: { "content-type": "application/json", "sec-fetch-site": "cross-site" },
        body: "{}",
      }),
      ctx(["presence"]),
    );
    expect(crossSite.status).toBe(403);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("forwards allowed public routes without attaching the operator token", async () => {
    process.env.NEXORA_COORDINATOR_URL = "http://coord:8000/";
    process.env.NEXORA_OPERATOR_TOKEN = "dmo_super_secret";
    const fetchSpy = vi.fn(async () => new Response(JSON.stringify({ items: [] }), { status: 200 }));
    vi.stubGlobal("fetch", fetchSpy);

    const res = await joinGet(new Request("http://localhost:3000/api/join/pending?code=NXR-1"), ctx(["pending"]));
    expect(res.status).toBe(200);
    expect(res.headers.get("cache-control")).toBe("no-store");
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [url, init] = fetchSpy.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://coord:8000/invites/pending?code=NXR-1");
    expect((init.headers as Headers).get("authorization")).toBeNull();
  });

  it("forwards POST /respond and returns 502 if coordinator is unreachable", async () => {
    process.env.NEXORA_COORDINATOR_URL = "http://coord:8000";
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new TypeError("fetch failed");
      }),
    );

    const res = await joinPost(
      new Request("http://localhost:3000/api/join/NXR-1234/respond", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ action: "accept", hostname: "friend-pc" }),
      }),
      ctx(["NXR-1234", "respond"]),
    );
    expect(res.status).toBe(502);
    expect((await res.json()).error.code).toBe("COORDINATOR_UNREACHABLE");
  });
});

describe("/api/cluster/connect-info", () => {
  const originalEnv = { ...process.env };

  afterEach(() => {
    process.env = { ...originalEnv };
  });

  it("does not expose NEXORA_AUTH_JOIN_TOKEN by default", async () => {
    process.env.NEXORA_AUTH_JOIN_TOKEN = "dmj_secret_should_not_leak";
    delete process.env.NEXORA_ALLOW_CONNECT_INFO_TOKEN;
    const res = await getConnectInfo();
    expect(res.status).toBe(200);
    expect(res.headers.get("cache-control")).toBe("no-store");
    const body = (await res.json()) as { joinToken: string | null; urls: unknown[]; joinPortalUrls: unknown[] };
    expect(body.joinToken).toBeNull();
    expect(Array.isArray(body.urls)).toBe(true);
    expect(Array.isArray(body.joinPortalUrls)).toBe(true);
  });

  it("returns joinToken only when explicitly opted in", async () => {
    process.env.NEXORA_AUTH_JOIN_TOKEN = "dmj_opted_in";
    process.env.NEXORA_ALLOW_CONNECT_INFO_TOKEN = "true";
    const res = await getConnectInfo();
    const body = (await res.json()) as { joinToken: string | null };
    expect(body.joinToken).toBe("dmj_opted_in");
  });
});
