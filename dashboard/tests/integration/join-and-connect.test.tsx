import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AppShell } from "@/components/app-shell";
import { JoinView } from "@/views/join-view";
import { NodesView } from "@/views/nodes-view";
import { BASE } from "../handlers";
import { navigation } from "../navigation";
import { server } from "../server";
import { renderWithClient } from "../utils";

const JOIN_BASE = "http://localhost:3000/api/join";

const sampleInvite = (overrides: Partial<Record<string, unknown>> = {}) => ({
  id: "inv-1",
  code: "NXR-AB12",
  target_name: "Rahul-Laptop",
  target_ip: "192.168.1.50",
  message: "Join our cluster!",
  status: "pending",
  expires_at: "2030-01-01T12:00:00Z",
  server_hostname: "host-server",
  coordinator_url: "http://192.168.1.10:8000",
  ...overrides,
});

describe("JoinView", () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
  });

  it("polls pending invites with initialCode and announces device when named", async () => {
    const pendingCodes: Array<string | null> = [];
    const presenceBodies: Array<Record<string, unknown>> = [];
    server.use(
      http.get(`${JOIN_BASE}/pending`, ({ request }) => {
        pendingCodes.push(new URL(request.url).searchParams.get("code"));
        return HttpResponse.json({ items: [sampleInvite()] });
      }),
      http.post(`${JOIN_BASE}/presence`, async ({ request }) => {
        presenceBodies.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({
          invites: [sampleInvite()],
          server_hostname: "host-server",
          coordinator_url: "http://192.168.1.10:8000",
        });
      }),
    );

    renderWithClient(<JoinView initialCode="NXR-AB12" />);
    expect(await screen.findByText("NXR-AB12")).toBeInTheDocument();
    expect(pendingCodes).toContain("NXR-AB12");

    await userEvent.type(screen.getByLabelText("Your device name"), "Alex");
    await waitFor(() => expect(presenceBodies.some((b) => b.display_name === "Alex")).toBe(true));
    expect(await screen.findByText(/Visible to host-server as "Alex"/)).toBeInTheDocument();
  });

  it("accepts an invite and shows single-use ticket commands without master token", async () => {
    server.use(
      http.get(`${JOIN_BASE}/pending`, () => HttpResponse.json({ items: [sampleInvite()] })),
      http.post(`${JOIN_BASE}/NXR-AB12/respond`, async ({ request }) => {
        const body = (await request.json()) as { action: string };
        expect(body.action).toBe("accept");
        return HttpResponse.json({
          invite: sampleInvite({ status: "accepted" }),
          registration_token: "nxt_single_use_ticket",
          coordinator_url: "http://192.168.1.10:8000",
        });
      }),
    );

    renderWithClient(<JoinView />);
    await userEvent.click(await screen.findByRole("button", { name: "Accept & Connect" }));
    expect(await screen.findByText("Invite NXR-AB12 accepted!")).toBeInTheDocument();
    expect(document.body.textContent).toContain("nxt_single_use_ticket");
    expect(document.body.textContent).not.toContain("NEXORA_AUTH_JOIN_TOKEN");
    expect(document.body.textContent).not.toContain("dmj_");
  });

  it("declines an invite and surfaces server errors", async () => {
    let fail = false;
    server.use(
      http.get(`${JOIN_BASE}/pending`, () => HttpResponse.json({ items: [sampleInvite()] })),
      http.post(`${JOIN_BASE}/NXR-AB12/respond`, () =>
        fail
          ? HttpResponse.json({ error: { message: "Invite expired" } }, { status: 410 })
          : HttpResponse.json({ invite: sampleInvite({ status: "declined" }) }),
      ),
    );

    renderWithClient(<JoinView />);
    await userEvent.click(await screen.findByRole("button", { name: "Decline" }));
    fail = true;
    await userEvent.click(screen.getByRole("button", { name: "Accept & Connect" }));
    expect(await screen.findByText("Invite expired")).toBeInTheDocument();
  });

  it("shows a retryable message when the coordinator cannot be reached", async () => {
    server.use(http.get(`${JOIN_BASE}/pending`, () => HttpResponse.error()));
    renderWithClient(<JoinView />);
    expect(await screen.findByText(/Cannot reach the Nexora server right now/)).toBeInTheDocument();
  });

  it("renders the standalone join shell inside AppShell", () => {
    navigation.pathname = "/join";
    renderWithClient(
      <AppShell>
        <div>join content</div>
      </AppShell>,
    );
    expect(screen.getByText("Nexora · Join Cluster")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Operations console/ })).toHaveAttribute("href", "/dashboard");
    expect(screen.getByText("join content")).toBeInTheDocument();
  });
});

describe("NodesView ConnectDevicePanel", () => {
  it("shows waiting devices, sends/revokes invites, copies link, and handles null joinToken", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });

    let revokeStatus = 204;
    const deletedIds: string[] = [];
    server.use(
      http.get("http://localhost:3000/api/cluster/connect-info", () =>
        HttpResponse.json({
          hostname: "host-server",
          httpPort: 8000,
          discoveryPort: 8478,
          invitePort: 8479,
          urls: [{ name: "Wi-Fi", url: "http://192.168.1.10:8000" }],
          joinPortalUrls: [{ name: "Wi-Fi", url: "http://192.168.1.10:3000/join" }],
          joinToken: null,
        }),
      ),
      http.get(`${BASE}/invites/devices`, () =>
        HttpResponse.json({
          items: [
            {
              device_id: "dev-1",
              hostname: "rahul-laptop",
              display_name: "Rahul-Laptop",
              ip_address: "192.168.1.50",
              source: "browser",
              os_type: "windows",
              cpu_cores: 8,
              ram_total_mib: 16384,
              gpu_model: "RTX 4060",
              docker_available: true,
              last_seen_at: "2030-01-01T11:59:00Z",
            },
          ],
        }),
      ),
      http.get(`${BASE}/invites`, () =>
        HttpResponse.json({
          items: [
            {
              id: "inv-pending",
              code: "NXR-PEND",
              target_name: "Rahul-Laptop",
              target_ip: "192.168.1.50",
              message: "Join!",
              status: "pending",
              accepted_node_id: null,
              accepted_by_hostname: null,
              token_consumed: false,
              created_at: "2030-01-01T11:55:00Z",
              expires_at: "2030-01-01T12:15:00Z",
            },
            {
              id: "inv-connected",
              code: "NXR-CONN",
              target_name: "Lab-Box",
              target_ip: null,
              message: null,
              status: "accepted",
              accepted_node_id: "node-1",
              accepted_by_hostname: "lab-box-real",
              token_consumed: true,
              created_at: "2030-01-01T11:00:00Z",
              expires_at: "2030-01-01T11:15:00Z",
            },
          ],
        }),
      ),
      http.post(`${BASE}/invites`, async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({
          id: "inv-new",
          code: "NXR-NEW1",
          target_name: body.target_name,
          target_ip: body.target_ip,
          message: body.message,
          status: "pending",
          accepted_node_id: null,
          accepted_by_hostname: null,
          token_consumed: false,
          created_at: "2030-01-01T11:59:00Z",
          expires_at: "2030-01-01T12:14:00Z",
        });
      }),
      http.delete(`${BASE}/invites/:id`, ({ params }) => {
        deletedIds.push(String(params.id));
        return new HttpResponse(null, { status: revokeStatus });
      }),
    );

    renderWithClient(<NodesView />);
    await userEvent.click(await screen.findByRole("button", { name: "Connect device" }));

    const waitingName = await screen.findByText("Rahul-Laptop", { selector: "p" });
    expect(waitingName).toBeInTheDocument();
    expect(await screen.findByText("Connected")).toBeInTheDocument();
    expect(screen.getByText("Pending")).toBeInTheDocument();
    expect(screen.getByText("lab-box-real")).toBeInTheDocument();
    expect(screen.getByText(/<NEXORA_AUTH_JOIN_TOKEN>/)).toBeInTheDocument();

    const waitingRow = waitingName.closest("div")?.parentElement as HTMLElement;
    await userEvent.click(within(waitingRow).getByRole("button", { name: "Send Invite" }));
    expect(await screen.findByText(/Invite NXR-NEW1 sent to Rahul-Laptop/)).toBeInTheDocument();

    const pendingRow = screen.getByText("NXR-PEND").closest("tr") as HTMLElement;
    await userEvent.click(within(pendingRow).getByRole("button", { name: "Link" }));
    expect(writeText).toHaveBeenCalledWith("http://192.168.1.10:3000/join?code=NXR-PEND");

    await userEvent.click(within(pendingRow).getByRole("button", { name: "Revoke" }));
    await waitFor(() => expect(deletedIds).toEqual(["inv-pending"]));

    revokeStatus = 500;
    await userEvent.click(within(pendingRow).getByRole("button", { name: "Revoke" }));
    expect(await screen.findByText("Could not revoke invite (HTTP 500).")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Close connect panel" }));
    expect(screen.queryByText("Connect a device (Send Invite)")).toBeNull();
  });
});
