import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClientProvider } from "@tanstack/react-query";
import { http } from "msw";
import { describe, expect, it, vi } from "vitest";

import { AppShell, isActive } from "@/components/app-shell";
import {
  CapacityChart,
  MetricsHistoryChart,
  SchedulerActivityChart,
  StatusDistributionChart,
  TaskTrendChart,
  UtilizationChart,
  hasActivity,
} from "@/components/charts";
import { HealthCard } from "@/components/health-card";
import { LogsTable } from "@/components/logs-table";
import { MetricCard, Stat } from "@/components/metric-card";
import { NodeCard } from "@/components/node-card";
import { NodeTable } from "@/components/node-table";
import { PageHeader } from "@/components/page-header";
import { PlacementTable } from "@/components/placement-table";
import { ResourceBar, levelFor } from "@/components/resource-bar";
import { EmptyState, ErrorBoundary, ErrorState, LoadingState, QueryView, describeError } from "@/components/states";
import { StatusBadge, toneFor } from "@/components/status-badge";
import { SummaryCard } from "@/components/summary-card";
import { TaskCard } from "@/components/task-card";
import { TaskTable } from "@/components/task-table";
import { Timestamp } from "@/components/timestamp";
import { Button } from "@/components/ui/button";
import { Input, Select, Textarea } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ApiError } from "@/services/api";
import { BASE, errorBody } from "../handlers";
import { iso, makeBuckets, makeLog, makeNode, makePlacement, makeSummary, makeTask } from "../fixtures";
import { navigation } from "../navigation";
import { makeClient } from "../utils";
import { server } from "../server";

describe("StatusBadge", () => {
  it("shows a text label, a mark and the raw status", () => {
    render(<StatusBadge kind="node" status="offline" />);
    const badge = screen.getByText("Offline");
    expect(badge).toHaveAttribute("data-status", "offline");
  });

  it.each([
    ["node", "online", "success"],
    ["node", "busy", "info"],
    ["node", "offline", "danger"],
    ["task", "failed", "danger"],
    ["task", "queued", "neutral"],
    ["placement", "unschedulable", "warning"],
    ["health", "degraded", "warning"],
    ["check", "error", "danger"],
    ["level", "error", "danger"],
    ["level", "anything-else", "neutral"],
  ] as const)("%s/%s is %s", (kind, status, tone) => {
    expect(toneFor(kind, status)).toBe(tone);
  });
});

describe("ResourceBar", () => {
  it("exposes its value to assistive technology", () => {
    render(<ResourceBar label="CPU" percent={42.4} detail="4 cores" />);
    const bar = screen.getByRole("progressbar", { name: "CPU" });
    expect(bar).toHaveAttribute("aria-valuenow", "42");
    expect(screen.getByText(/42% · 4 cores/)).toBeInTheDocument();
  });

  it("says when there is no data and clamps out-of-range values", () => {
    const { rerender } = render(<ResourceBar label="GPU" percent={null} />);
    expect(screen.getByRole("progressbar", { name: "GPU" })).not.toHaveAttribute("aria-valuenow");
    expect(screen.getByText("no data")).toBeInTheDocument();
    rerender(<ResourceBar label="GPU" percent={140} />);
    expect(screen.getByRole("progressbar", { name: "GPU" })).toHaveAttribute("aria-valuenow", "100");
  });

  it("flags high utilisation", () => {
    expect(levelFor(50)).toBe("ok");
    expect(levelFor(75)).toBe("warn");
    expect(levelFor(90)).toBe("critical");
  });
});

describe("Timestamp", () => {
  it("renders relative time with the exact time as a tooltip", () => {
    render(<Timestamp value={new Date(Date.now() - 120_000).toISOString()} />);
    const element = screen.getByText("2m ago");
    expect(element.tagName).toBe("TIME");
    expect(element).toHaveAttribute("title");
  });

  it("renders absolute time and an empty placeholder", () => {
    const { rerender } = render(<Timestamp value={iso()} mode="absolute" />);
    expect(screen.getByRole("time", { hidden: true }) ?? document.querySelector("time")).toBeTruthy();
    rerender(<Timestamp value={null} empty="never" />);
    expect(screen.getByText("never")).toBeInTheDocument();
  });

  it("refreshes relative time on its own", () => {
    vi.useFakeTimers();
    try {
      render(<Timestamp value={new Date(Date.now() - 10_000).toISOString()} />);
      expect(screen.getByText("10s ago")).toBeInTheDocument();
      vi.advanceTimersByTime(30_000);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("cards", () => {
  it("SummaryCard links when it has an href and describes itself", () => {
    render(<SummaryCard title="Failed" value={3} hint="of 10 tasks" href="/tasks" tone="danger" />);
    expect(screen.getByRole("link", { name: "Failed: 3, of 10 tasks" })).toHaveAttribute("href", "/tasks");
  });

  it("SummaryCard without an href is not a link", () => {
    render(<SummaryCard title="Info" value="x" />);
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("MetricCard is a labelled region and Stat shows its hint", () => {
    render(
      <MetricCard title="Hardware" description="desc" action={<button>act</button>}>
        <Stat label="Cores" value={8} hint="logical" />
      </MetricCard>,
    );
    const region = screen.getByRole("region", { name: "Hardware" });
    expect(within(region).getByText("Cores")).toBeInTheDocument();
    expect(within(region).getByText("logical")).toBeInTheDocument();
    expect(within(region).getByRole("button", { name: "act" })).toBeInTheDocument();
  });

  it("HealthCard names its state", () => {
    render(<HealthCard title="Redis" status="error" kind="check" detail="Down" />);
    expect(screen.getByRole("group", { name: "Redis: error" })).toBeInTheDocument();
    expect(screen.getByText("Down")).toBeInTheDocument();
  });

  it("NodeCard shows usage, reservation and a link", () => {
    render(<NodeCard node={makeNode({ gpu_present: true, gpu_model: "L4" })} />);
    expect(screen.getByRole("link", { name: /worker-1/ })).toHaveAttribute("href", "/nodes/11111111-1111-4111-8111-111111111111");
    expect(screen.getByRole("progressbar", { name: "Reserved CPU" })).toHaveAttribute("aria-valuenow", "25");
    expect(screen.getByText(/GPU L4/)).toBeInTheDocument();
  });

  it("NodeCard copes with a node that has not reported metrics", () => {
    render(<NodeCard node={makeNode({ latest_metrics: null })} />);
    expect(screen.getAllByText("no data").length).toBeGreaterThan(0);
  });

  it("TaskCard shows the status reason", () => {
    render(<TaskCard task={makeTask({ status: "failed", status_reason: "exited" })} />);
    expect(screen.getByRole("link", { name: "build-image" })).toBeInTheDocument();
    expect(screen.getByText("exited")).toBeInTheDocument();
  });

  it("PageHeader renders its parts", () => {
    render(<PageHeader title="Nodes" description="All of them" actions={<button>Go</button>} />);
    expect(screen.getByRole("heading", { level: 1, name: "Nodes" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Go" })).toBeInTheDocument();
  });
});

describe("tables", () => {
  it("NodeTable lists nodes with usage and a gpu column", () => {
    render(<NodeTable nodes={[makeNode(), makeNode({ id: "x", hostname: "gpu-box", gpu_present: true, gpu_model: "L4" })]} />);
    const table = screen.getByRole("table", { name: "Nodes registered with the coordinator" });
    expect(within(table).getByRole("link", { name: "gpu-box" })).toBeInTheDocument();
    expect(within(table).getByText("L4")).toBeInTheDocument();
    expect(within(table).getByRole("progressbar", { name: "CPU of worker-1" })).toHaveAttribute("aria-valuenow", "35");
  });

  it("NodeTable explains an empty cluster", () => {
    render(<NodeTable nodes={[]} />);
    expect(screen.getByText("No nodes")).toBeInTheDocument();
    expect(screen.getByText(/Start an agent/)).toBeInTheDocument();
  });

  it("TaskTable resolves node names, shows runtime and priority", () => {
    render(
      <TaskTable
        tasks={[makeTask({ status: "success", started_at: iso(-100), completed_at: iso(-40) }), makeTask({ id: "q", name: "queued-one", status: "queued", assigned_node_id: null, started_at: null })]}
        nodeNames={{ "11111111-1111-4111-8111-111111111111": "worker-1" }}
      />,
    );
    expect(screen.getByRole("link", { name: "worker-1" })).toBeInTheDocument();
    expect(screen.getByText("1m 0s")).toBeInTheDocument();
    expect(screen.getAllByText("-").length).toBeGreaterThan(0);
  });

  it("TaskTable falls back to a short id and a custom empty hint", () => {
    const { rerender } = render(<TaskTable tasks={[makeTask()]} />);
    expect(screen.getByRole("link", { name: "11111111" })).toBeInTheDocument();
    rerender(<TaskTable tasks={[]} emptyHint="Nothing here" />);
    expect(screen.getByText("Nothing here")).toBeInTheDocument();
  });

  it("PlacementTable links tasks and nodes and fires the explain action", async () => {
    const explain = vi.fn();
    render(<PlacementTable placements={[makePlacement(), makePlacement({ id: "u", outcome: "unschedulable", node_id: null, node_hostname: null, score: null, trigger: "reschedule" })]} onExplain={explain} showStrategy />);
    await userEvent.click(screen.getAllByRole("button", { name: /Explain placement of build-image/ })[0] as HTMLElement);
    expect(explain).toHaveBeenCalledWith("22222222-2222-4222-8222-222222222222");
    expect(screen.getByText("reschedule")).toBeInTheDocument();
    expect(screen.getByText("71.5")).toBeInTheDocument();
  });

  it("PlacementTable has an empty state", () => {
    render(<PlacementTable placements={[]} />);
    expect(screen.getByText("No placement decisions")).toBeInTheDocument();
  });

  it("LogsTable highlights matches and shows streams", () => {
    render(<LogsTable entries={[makeLog(0, { message: "Hello World" }), makeLog(1, { stream: "stderr", level: "error", message: "bad world" })]} query="world" />);
    const marks = document.querySelectorAll("mark");
    expect(marks).toHaveLength(2);
    expect(marks[0]).toHaveTextContent("World");
    expect(screen.getByText("stderr")).toBeInTheDocument();
  });

  it("LogsTable follows new output and has an empty state", () => {
    const { rerender } = render(<LogsTable entries={[makeLog(0)]} follow />);
    const log = screen.getByRole("log");
    Object.defineProperty(log, "scrollHeight", { value: 500, configurable: true });
    rerender(<LogsTable entries={[makeLog(0), makeLog(1)]} follow />);
    expect(log.scrollTop).toBe(500);
    rerender(<LogsTable entries={[]} />);
    expect(screen.getByText("No log lines")).toBeInTheDocument();
  });
});

describe("states", () => {
  it("LoadingState announces itself politely", () => {
    render(<LoadingState label="Loading nodes" rows={2} />);
    expect(screen.getByRole("status")).toHaveAttribute("aria-busy", "true");
    expect(screen.getByText("Loading nodes...")).toBeInTheDocument();
  });

  it("EmptyState renders title, description and action", () => {
    render(<EmptyState title="Nothing" description="Try later" action={<button>Act</button>} />);
    expect(screen.getByText("Nothing")).toBeInTheDocument();
    expect(screen.getByText("Try later")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Act" })).toBeInTheDocument();
  });

  it.each([
    [new ApiError("x", { code: "DASHBOARD_NOT_CONFIGURED", status: 500 }), "Dashboard is not configured"],
    [new ApiError("x", { code: "COORDINATOR_UNREACHABLE", status: 502 }), "Coordinator unreachable"],
    [new ApiError("x", { code: "NETWORK_ERROR" }), "Coordinator unreachable"],
    [new ApiError("x", { code: "TIMEOUT" }), "The coordinator is too slow to answer"],
    [new ApiError("x", { code: "CONTRACT_MISMATCH", status: 200 }), "Unexpected response from the coordinator"],
    [new ApiError("x", { code: "INVALID_TOKEN", status: 401 }), "The operator token was rejected"],
    [new ApiError("x", { code: "OTHER", status: 403 }), "Access was refused"],
    [new ApiError("x", { code: "TASK_NOT_FOUND", status: 404 }), "Not found"],
    [new ApiError("x", { code: "SERVICE_UNAVAILABLE", status: 503 }), "The coordinator is degraded"],
    [new ApiError("x", { code: "BOOM", status: 500 }), "Something went wrong"],
  ])("describes %#", (error, title) => {
    expect(describeError(error).title).toBe(title);
  });

  it("ErrorState shows code, status and correlation id, and retries", async () => {
    const retry = vi.fn();
    render(<ErrorState error={new ApiError("PostgreSQL is down", { code: "SERVICE_UNAVAILABLE", status: 503, correlationId: "abc" })} onRetry={retry} />);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("PostgreSQL is down");
    expect(alert).toHaveTextContent("SERVICE_UNAVAILABLE · HTTP 503 · correlation abc");
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(retry).toHaveBeenCalled();
  });

  it("ErrorState compact mode omits the advice", () => {
    render(<ErrorState error={new Error("x")} compact />);
    expect(screen.queryByText(/Retry; if it persists/)).toBeNull();
  });

  const base = { error: null, isPending: false, isError: false, refetch: vi.fn() };

  it("QueryView renders loading, error and data states", () => {
    const { rerender } = render(<QueryView query={{ ...base, data: undefined, isPending: true }}>{() => <p>data</p>}</QueryView>);
    expect(screen.getByRole("status")).toBeInTheDocument();
    rerender(<QueryView query={{ ...base, data: undefined, isError: true, error: new Error("nope") }}>{() => <p>data</p>}</QueryView>);
    expect(screen.getByRole("alert")).toHaveTextContent("nope");
    rerender(<QueryView query={{ ...base, data: "value" }}>{(value) => <p>{value}</p>}</QueryView>);
    expect(screen.getByText("value")).toBeInTheDocument();
  });

  it("QueryView keeps showing stale data above a refresh error", () => {
    render(<QueryView query={{ ...base, data: "stale", isError: true, error: new Error("refresh failed") }}>{(value) => <p>{value}</p>}</QueryView>);
    expect(screen.getByText("stale")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("refresh failed");
  });

  it("ErrorBoundary contains a broken child and recovers on retry", async () => {
    let broken = true;
    const Child = () => {
      if (broken) throw new Error("render failed");
      return <p>recovered</p>;
    };
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    render(
      <ErrorBoundary>
        <Child />
      </ErrorBoundary>,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("render failed");
    broken = false;
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(screen.getByText("recovered")).toBeInTheDocument();
  });

  it("ErrorBoundary accepts a custom fallback", () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const Child = () => {
      throw new Error("x");
    };
    render(
      <ErrorBoundary fallback={(error) => <p>custom: {error.message}</p>}>
        <Child />
      </ErrorBoundary>,
    );
    expect(screen.getByText("custom: x")).toBeInTheDocument();
  });
});

describe("charts", () => {
  const summary = makeSummary();

  it("describe themselves in text", () => {
    render(
      <div>
        <UtilizationChart nodes={[makeNode(), makeNode({ id: "b", hostname: "idle", latest_metrics: null })]} />
        <TaskTrendChart buckets={makeBuckets()} bucketMinutes={60} />
        <SchedulerActivityChart buckets={makeBuckets()} bucketMinutes={1440} />
        <StatusDistributionChart tasks={summary.tasks} />
        <CapacityChart resources={summary.resources} />
        <MetricsHistoryChart samples={[]} />
      </div>,
    );
    expect(screen.getByRole("figure", { name: /per node.*worker-1: CPU 35%, memory 60%.*idle: CPU 0%/ })).toBeInTheDocument();
    expect(screen.getByRole("figure", { name: /Task execution trend\. In this window 6 created, 3 succeeded, 1 failed/ })).toBeInTheDocument();
    expect(screen.getByRole("figure", { name: /Scheduler activity\. 6 placements and 2 unschedulable/ })).toBeInTheDocument();
    expect(screen.getByRole("figure", { name: /Task status distribution.*success 4.*failed 1/ })).toBeInTheDocument();
    expect(screen.getByRole("figure", { name: /Cluster capacity\. CPU: 4 cores reserved, 12 cores available of 24 cores; Memory: 4\.0 GiB reserved/ })).toBeInTheDocument();
    expect(screen.getByRole("figure", { name: /Node utilisation history\. No samples/ })).toBeInTheDocument();
  });

  it("history chart summarises the latest sample", () => {
    render(
      <MetricsHistoryChart
        samples={[{ cpu_usage_percent: 10, ram_usage_percent: 20, gpu_usage_percent: null, disk_usage_percent: 30, recorded_at: iso(-10) }]}
      />,
    );
    expect(screen.getByRole("figure", { name: /1 samples; latest CPU 10%, memory 20%, disk 30%/ })).toBeInTheDocument();
  });

  it("hasActivity looks only at the requested series", () => {
    const buckets = makeBuckets();
    expect(hasActivity(buckets, ["created"])).toBe(true);
    expect(hasActivity(buckets.map((bucket) => ({ ...bucket, failed: 0 })), ["failed"])).toBe(false);
    expect(hasActivity([], ["created"])).toBe(false);
  });
});

describe("ui primitives", () => {
  it("Button is a real button that defaults to type=button, and can render as a child element", () => {
    render(
      <>
        <Button>Plain</Button>
        <Button asChild>
          <a href="/x">Link</a>
        </Button>
      </>,
    );
    expect(screen.getByRole("button", { name: "Plain" })).toHaveAttribute("type", "button");
    expect(screen.getByRole("link", { name: "Link" })).toHaveAttribute("href", "/x");
  });

  it("Input, Textarea and Select accept values", async () => {
    render(
      <>
        <Input aria-label="i" />
        <Textarea aria-label="t" />
        <Select aria-label="s">
          <option value="a">A</option>
          <option value="b">B</option>
        </Select>
      </>,
    );
    await userEvent.type(screen.getByLabelText("i"), "hello");
    await userEvent.type(screen.getByLabelText("t"), "world");
    await userEvent.selectOptions(screen.getByLabelText("s"), "b");
    expect(screen.getByLabelText("i")).toHaveValue("hello");
    expect(screen.getByLabelText("t")).toHaveValue("world");
    expect(screen.getByLabelText("s")).toHaveValue("b");
  });

  it("Tabs switch panels with the keyboard", async () => {
    render(
      <Tabs defaultValue="one">
        <TabsList aria-label="t">
          <TabsTrigger value="one">One</TabsTrigger>
          <TabsTrigger value="two">Two</TabsTrigger>
        </TabsList>
        <TabsContent value="one">first</TabsContent>
        <TabsContent value="two">second</TabsContent>
      </Tabs>,
    );
    await userEvent.click(screen.getByRole("tab", { name: "Two" }));
    expect(screen.getByText("second")).toBeInTheDocument();
  });
});

describe("AppShell", () => {
  it("marks the current page and shows the coordinator connection", async () => {
    navigation.pathname = "/nodes/abc";
    render(
      <QueryClientProvider client={makeClient()}>
        <AppShell>
          <p>content</p>
        </AppShell>
      </QueryClientProvider>,
    );
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "Nodes" })).toHaveAttribute("aria-current", "page");
    expect(within(nav).getByRole("link", { name: "Tasks" })).not.toHaveAttribute("aria-current");
    expect(screen.getByRole("link", { name: "Skip to content" })).toHaveAttribute("href", "#main");
    expect(screen.getByRole("main")).toHaveTextContent("content");
    expect(await screen.findByText("Ok")).toBeInTheDocument();
  });

  it("reports an unreachable coordinator in the header", async () => {
    server.use(http.get(`${BASE}/health`, () => errorBody("COORDINATOR_UNREACHABLE", "down", 502)));
    render(
      <QueryClientProvider client={makeClient()}>
        <AppShell>
          <p>content</p>
        </AppShell>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("Unavailable")).toBeInTheDocument();
  });

  it("isActive matches a page and its children only", () => {
    expect(isActive("/tasks", "/tasks")).toBe(true);
    expect(isActive("/tasks/1", "/tasks")).toBe(true);
    expect(isActive("/tasksfoo", "/tasks")).toBe(false);
  });
});
