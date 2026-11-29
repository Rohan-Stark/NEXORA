import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { describe, expect, it } from "vitest";

import { DashboardView } from "@/views/dashboard-view";
import { HealthView } from "@/views/health-view";
import { LogsView } from "@/views/logs-view";
import { NodeDetailView } from "@/views/node-detail-view";
import { NodesView } from "@/views/nodes-view";
import { SchedulerView } from "@/views/scheduler-view";
import { TaskDetailView } from "@/views/task-detail-view";
import { TaskFormView } from "@/views/task-form-view";
import { TasksView } from "@/views/tasks-view";
import { BASE, NODES, TASKS, errorBody, page } from "../handlers";
import {
  iso,
  makeBrief,
  makeExplanation,
  makeLog,
  makeNode,
  makeNodeDetail,
  makeResult,
  makeStatus,
  makeSummary,
  makeTask,
  makeTaskDetail,
} from "../fixtures";
import { navigation } from "../navigation";
import { server } from "../server";
import { renderWithClient } from "../utils";

const NODE_ID = "11111111-1111-4111-8111-111111111111";
const TASK_ID = "22222222-2222-4222-8222-222222222222";

describe("DashboardView", () => {
  it("renders real summary figures, charts and recent activity", async () => {
    renderWithClient(<DashboardView />);

    expect(await screen.findByRole("link", { name: /^Nodes online: 2 \/ 3/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /^Offline or stale: 1/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /^Running: 3/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /^Queued: 2/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /^Succeeded: 4/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /^Failed: 1/ })).toBeInTheDocument();
    expect(screen.getByText("12 cores")).toBeInTheDocument();
    expect(screen.getByText("28.0 GiB")).toBeInTheDocument();

    expect(await screen.findByRole("figure", { name: /per node/ })).toBeInTheDocument();
    expect(screen.getByRole("figure", { name: /Cluster capacity/ })).toBeInTheDocument();
    expect(screen.getByRole("figure", { name: /Task execution trend/ })).toBeInTheDocument();
    expect(screen.getByRole("figure", { name: /Task status distribution/ })).toBeInTheDocument();
    expect(screen.getByRole("figure", { name: /Scheduler activity/ })).toBeInTheDocument();

    const failures = screen.getByRole("table", { name: "Recent failures" });
    expect(within(failures).getByRole("link", { name: "flaky-test" })).toBeInTheDocument();
    expect(within(screen.getByRole("table", { name: "Recent executions" })).getByText("worker-1")).toBeInTheDocument();
    expect(screen.getByRole("table", { name: /Scheduler placement decisions/ })).toBeInTheDocument();
  });

  it("asks the coordinator for the selected time window", async () => {
    const windows: string[] = [];
    server.use(
      http.get(`${BASE}/cluster/summary`, ({ request }) => {
        const params = new URL(request.url).searchParams;
        windows.push(`${params.get("window_hours")}/${params.get("bucket_minutes")}`);
        return HttpResponse.json(makeSummary());
      }),
    );
    renderWithClient(<DashboardView />);
    await screen.findByRole("link", { name: /^Nodes online/ });
    await userEvent.selectOptions(screen.getByLabelText("Time window"), "Last hour");
    await waitFor(() => expect(windows).toContain("1/5"));
    expect(windows[0]).toBe("24/60");
  });

  it("explains an empty cluster instead of showing blank charts", async () => {
    server.use(
      http.get(`${BASE}/nodes`, () => HttpResponse.json(page([]))),
      http.get(`${BASE}/cluster/summary`, () =>
        HttpResponse.json(
          makeSummary({
            nodes: { total: 0, online: 0, busy: 0, offline: 0, gpu: 0, stale: 0 },
            tasks: { total: 0, created: 0, queued: 0, assigned: 0, running: 0, success: 0, failed: 0 },
            activity: [],
            unresponsive_nodes: [],
            recent: { registrations: [], executions: [], failures: [], placements: [] },
          }),
        ),
      ),
    );
    renderWithClient(<DashboardView />);
    expect(await screen.findByText("No nodes yet")).toBeInTheDocument();
    expect(screen.getByText("No nodes are reporting.")).toBeInTheDocument();
    expect(screen.getByText("No capacity: no nodes.")).toBeInTheDocument();
    expect(screen.getByText("No task activity in this window.")).toBeInTheDocument();
    expect(screen.getByText("No tasks yet.")).toBeInTheDocument();
    expect(screen.getByText("The scheduler made no decisions in this window.")).toBeInTheDocument();
    expect(screen.getByText("No task has finished yet.")).toBeInTheDocument();
    expect(screen.getByText("No task has failed.")).toBeInTheDocument();
  });

  it("shows a meaningful error and recovers on retry", async () => {
    let failing = true;
    server.use(http.get(`${BASE}/cluster/summary`, () => (failing ? errorBody("SERVICE_UNAVAILABLE", "PostgreSQL is unavailable", 503) : HttpResponse.json(makeSummary()))));
    renderWithClient(<DashboardView />);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The coordinator is degraded");
    expect(alert).toHaveTextContent("PostgreSQL is unavailable");
    failing = false;
    await userEvent.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("link", { name: /^Nodes online/ })).toBeInTheDocument();
  });
});

describe("NodesView", () => {
  it("lists nodes, then filters through the API", async () => {
    const seen: URLSearchParams[] = [];
    server.use(
      http.get(`${BASE}/nodes`, ({ request }) => {
        const params = new URL(request.url).searchParams;
        seen.push(params);
        return HttpResponse.json(page(params.get("os_type") === "macos" ? [makeNode({ hostname: "mac-mini", os_type: "macos" })] : NODES));
      }),
    );
    renderWithClient(<NodesView />);
    const table = await screen.findByRole("table", { name: "Nodes registered with the coordinator" });
    expect(within(table).getByRole("link", { name: "gpu-box" })).toBeInTheDocument();

    await userEvent.selectOptions(screen.getByLabelText("Operating system"), "macos");
    expect(await screen.findByRole("link", { name: "mac-mini" })).toBeInTheDocument();
    expect(seen.at(-1)?.get("os_type")).toBe("macos");

    await userEvent.selectOptions(screen.getByLabelText("GPU"), "yes");
    await userEvent.selectOptions(screen.getByLabelText("Status"), "busy");
    await waitFor(() => expect(seen.at(-1)?.getAll("status")).toEqual(["busy"]));
    expect(seen.at(-1)?.get("gpu_present")).toBe("true");

    await userEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    await waitFor(() => expect(seen.at(-1)?.has("os_type")).toBe(false));
  });

  it("switches to the card layout", async () => {
    renderWithClient(<NodesView />);
    await screen.findByRole("table", { name: "Nodes registered with the coordinator" });
    await userEvent.click(screen.getByRole("tab", { name: "Cards" }));
    expect(await screen.findAllByRole("progressbar", { name: "Memory" })).toHaveLength(2);
  });

  it("says so when a filter matches nothing", async () => {
    server.use(http.get(`${BASE}/nodes`, () => HttpResponse.json(page([]))));
    renderWithClient(<NodesView />);
    expect(await screen.findByText("No nodes")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Status"), "offline");
    expect(await screen.findByText("No node matches these filters.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "Cards" }));
    expect(screen.getByText("No node matches these filters.")).toBeInTheDocument();
  });

  it("loads further pages on demand", async () => {
    server.use(
      http.get(`${BASE}/nodes`, ({ request }) => {
        const cursor = new URL(request.url).searchParams.get("cursor");
        return HttpResponse.json(cursor ? page([makeNode({ id: "p2", hostname: "second-page" })]) : page([makeNode()], "next-1"));
      }),
    );
    renderWithClient(<NodesView />);
    await userEvent.click(await screen.findByRole("button", { name: "Load more" }));
    expect(await screen.findByRole("link", { name: "second-page" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("shows an error with retry when the API fails", async () => {
    server.use(http.get(`${BASE}/nodes`, () => errorBody("INTERNAL_ERROR", "Database exploded", 500)));
    renderWithClient(<NodesView />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Database exploded");
  });
});

describe("NodeDetailView", () => {
  it("shows hardware, agent, allocation, usage, history and the node's tasks", async () => {
    renderWithClient(<NodeDetailView id={NODE_ID} />);
    expect(await screen.findByRole("heading", { level: 1, name: "worker-1" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Hardware" })).toHaveTextContent("16.0 GiB");
    expect(screen.getByRole("region", { name: "Agent" })).toHaveTextContent("0.1.0");
    expect(screen.getByRole("progressbar", { name: "Reserved CPU" })).toHaveAttribute("aria-valuenow", "25");
    expect(screen.getByRole("progressbar", { name: "CPU" })).toHaveAttribute("aria-valuenow", "35");
    expect(await screen.findByRole("figure", { name: /Node utilisation history/ })).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "build-image" })).toBeInTheDocument();
  });

  it("requests the chosen history window", async () => {
    const minutes: string[] = [];
    server.use(
      http.get(`${BASE}/nodes/:id`, ({ request }) => {
        minutes.push(new URL(request.url).searchParams.get("history_minutes") ?? "");
        return HttpResponse.json(makeNodeDetail());
      }),
    );
    renderWithClient(<NodeDetailView id={NODE_ID} />);
    await screen.findByRole("heading", { level: 1, name: "worker-1" });
    await userEvent.selectOptions(screen.getByLabelText("History window"), "Last 6 hours");
    await waitFor(() => expect(minutes).toContain("360"));
    expect(minutes[0]).toBe("60");
  });

  it("explains a missing history and a GPU node", async () => {
    server.use(http.get(`${BASE}/nodes/:id`, () => HttpResponse.json(makeNodeDetail({ metrics_history: [], gpu_present: true, gpu_model: "L4", latest_metrics: null, docker_available: false }))));
    renderWithClient(<NodeDetailView id={NODE_ID} />);
    expect(await screen.findByText("No heartbeat samples in this window.")).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Hardware" })).toHaveTextContent("L4");
    expect(screen.getByRole("region", { name: "Hardware" })).toHaveTextContent("not available");
  });

  it("shows the coordinator's not-found error", async () => {
    server.use(http.get(`${BASE}/nodes/:id`, () => errorBody("NODE_NOT_FOUND", "Node not found", 404)));
    renderWithClient(<NodeDetailView id="missing" />);
    expect(await screen.findByText("Not found")).toBeInTheDocument();
    expect(screen.getByText("Node not found")).toBeInTheDocument();
  });
});

describe("TasksView", () => {
  it("lists tasks with node names and filters by status and name", async () => {
    const seen: URLSearchParams[] = [];
    server.use(
      http.get(`${BASE}/tasks`, ({ request }) => {
        const params = new URL(request.url).searchParams;
        seen.push(params);
        return HttpResponse.json(page(params.get("status") === "failed" ? [makeTask({ name: "broken", status: "failed" })] : TASKS));
      }),
    );
    renderWithClient(<TasksView />);
    const table = await screen.findByRole("table", { name: "Tasks" });
    expect(within(table).getByRole("link", { name: "nightly-report" })).toBeInTheDocument();
    expect(await within(table).findAllByRole("link", { name: "worker-1" })).not.toHaveLength(0);

    await userEvent.selectOptions(screen.getByLabelText("Status"), "failed");
    expect(await screen.findByRole("link", { name: "broken" })).toBeInTheDocument();
    expect(seen.at(-1)?.getAll("status")).toEqual(["failed"]);

    await userEvent.type(screen.getByLabelText("Name (exact match)"), "broken");
    await waitFor(() => expect(seen.at(-1)?.get("name")).toBe("broken"));
    expect(screen.getByRole("link", { name: "New task" })).toHaveAttribute("href", "/tasks/new");

    await userEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    await waitFor(() => expect(seen.at(-1)?.has("name")).toBe(false));
  });

  it("explains an empty list, with and without filters", async () => {
    server.use(http.get(`${BASE}/tasks`, () => HttpResponse.json(page([]))));
    renderWithClient(<TasksView />);
    expect(await screen.findByText(/No task has been submitted yet/)).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Status"), "success");
    expect(await screen.findByText("No task matches these filters.")).toBeInTheDocument();
  });

  it("loads more tasks", async () => {
    server.use(
      http.get(`${BASE}/tasks`, ({ request }) =>
        HttpResponse.json(new URL(request.url).searchParams.get("cursor") ? page([makeTask({ id: "t2", name: "older" })]) : page([makeTask()], "c1")),
      ),
    );
    renderWithClient(<TasksView />);
    await userEvent.click(await screen.findByRole("button", { name: "Load more" }));
    expect(await screen.findByRole("link", { name: "older" })).toBeInTheDocument();
  });
});

describe("TaskDetailView", () => {
  it("shows a failed task's result, placement, history and logs", async () => {
    server.use(
      http.get(`${BASE}/tasks/:id`, () =>
        HttpResponse.json(
          makeTaskDetail({
            status: "failed",
            status_reason: "exited",
            completed_at: iso(-10),
            result: makeResult({
              success: false,
              exit_code: 1,
              error_message: "process exited with code 1",
              failure_category: "execution",
              retryable: false,
              recovery: "fix the script",
              container: { image: "python:3.12-alpine", peak_memory_mib: 256, oom_killed: true },
            }),
          }),
        ),
      ),
    );
    renderWithClient(<TaskDetailView id={TASK_ID} />);
    expect(await screen.findByRole("heading", { level: 1, name: "build-image" })).toBeInTheDocument();
    const result = screen.getByRole("region", { name: "Result" });
    expect(result).toHaveTextContent("Did not succeed");
    expect(result).toHaveTextContent("process exited with code 1");
    expect(result).toHaveTextContent("Suggested action: fix the script");
    expect(result).toHaveTextContent("Failure category");
    expect(result).toHaveTextContent("OOM killed");
    expect(within(result).getByRole("link", { name: "worker-1" })).toBeInTheDocument();

    const placement = screen.getByRole("region", { name: "Placement" });
    expect(placement).toHaveTextContent("placed on worker-1");
    expect(placement).toHaveTextContent("rejected: insufficient_cpu");
    expect(screen.getByRole("table", { name: "Task status transitions" })).toBeInTheDocument();
    expect(await screen.findByRole("log")).toHaveTextContent("boom");
    expect(screen.getByRole("link", { name: /Open in logs/ })).toHaveAttribute("href", `/logs?task=${TASK_ID}`);
  });

  it("explains a task that has not finished or been placed", async () => {
    server.use(http.get(`${BASE}/tasks/:id`, () => HttpResponse.json(makeTaskDetail({ status: "queued", assigned_node_id: null, placement: null, started_at: null, command: null, environment: {} }))));
    renderWithClient(<TaskDetailView id={TASK_ID} />);
    expect(await screen.findByText("The task has not finished yet.")).toBeInTheDocument();
    expect(screen.getByText("The scheduler has not decided about this task yet.")).toBeInTheDocument();
    expect(screen.getByText("not assigned")).toBeInTheDocument();
  });

  it("notes a finished task without a recorded result", async () => {
    server.use(http.get(`${BASE}/tasks/:id`, () => HttpResponse.json(makeTaskDetail({ status: "success", result: null, events: [] }))));
    renderWithClient(<TaskDetailView id={TASK_ID} />);
    expect(await screen.findByText("No result was recorded.")).toBeInTheDocument();
    expect(screen.getByText("No events.")).toBeInTheDocument();
  });

  it("shows the coordinator's error for an unknown task", async () => {
    server.use(http.get(`${BASE}/tasks/:id`, () => errorBody("TASK_NOT_FOUND", "Task not found", 404)));
    renderWithClient(<TaskDetailView id="missing" />);
    expect(await screen.findByText("Task not found")).toBeInTheDocument();
  });
});

describe("TaskFormView", () => {
  it("blocks an invalid submission with field messages and sends nothing", async () => {
    let posts = 0;
    server.use(http.post(`${BASE}/tasks`, () => { posts += 1; return HttpResponse.json(makeTaskDetail(), { status: 201 }); }));
    renderWithClient(<TaskFormView />);
    await userEvent.click(screen.getByRole("button", { name: "Submit task" }));
    expect(await screen.findByText("Name is required")).toBeInTheDocument();
    expect(screen.getByText("Image is required")).toBeInTheDocument();
    expect(posts).toBe(0);
  });

  it("submits the form as the API expects and opens the new task", async () => {
    let body: Record<string, unknown> | undefined;
    let key: string | null = null;
    server.use(
      http.post(`${BASE}/tasks`, async ({ request }) => {
        body = (await request.json()) as Record<string, unknown>;
        key = request.headers.get("idempotency-key");
        return HttpResponse.json(makeTaskDetail({ id: "new-task-id" }), { status: 201 });
      }),
    );
    renderWithClient(<TaskFormView />);
    await userEvent.type(screen.getByLabelText("Name", { exact: true }), "my-job");
    await userEvent.type(screen.getByLabelText("Image"), "python:3.12-alpine");
    await userEvent.type(screen.getByLabelText("Command"), "python{enter}-c{enter}print(1)");
    await userEvent.type(screen.getByLabelText("Environment"), "GREETING=hi");
    await userEvent.clear(screen.getByLabelText("Memory (MiB)"));
    await userEvent.type(screen.getByLabelText("Memory (MiB)"), "256");
    await userEvent.clear(screen.getByLabelText("Priority"));
    await userEvent.type(screen.getByLabelText("Priority"), "9");
    await userEvent.click(screen.getByLabelText("Requires a GPU"));
    await userEvent.type(screen.getByLabelText("GPU model"), "L4");
    await userEvent.selectOptions(screen.getByLabelText("Operating system"), "linux");
    await userEvent.click(screen.getByRole("button", { name: "Submit task" }));

    await waitFor(() => expect(navigation.push).toHaveBeenCalledWith("/tasks/new-task-id"));
    expect(key).toMatch(/^[0-9a-f-]{36}$/);
    expect(body).toMatchObject({
      name: "my-job",
      image: "python:3.12-alpine",
      command: ["python", "-c", "print(1)"],
      environment: { GREETING: "hi" },
      required_resources: { cpu_cores: 1, memory_mib: 256, gpu: true, gpu_model: "L4", os_type: "linux" },
      timeout_seconds: 3600,
      max_attempts: 1,
      priority: 9,
    });
  });

  it("shows the coordinator's validation message on the offending field", async () => {
    server.use(
      http.post(`${BASE}/tasks`, () =>
        HttpResponse.json(
          { error: { code: "VALIDATION_ERROR", message: "Request validation failed", details: [{ field: "image", problem: "is not a valid Docker image reference" }, { field: "environment.X", problem: "reserved" }], correlation_id: "c1" } },
          { status: 422 },
        ),
      ),
    );
    renderWithClient(<TaskFormView />);
    await userEvent.type(screen.getByLabelText("Name", { exact: true }), "job");
    await userEvent.type(screen.getByLabelText("Image"), "UPPER/case");
    await userEvent.click(screen.getByRole("button", { name: "Submit task" }));
    expect(await screen.findByText("is not a valid Docker image reference")).toBeInTheDocument();
    expect(screen.getByText("environment.X: reserved")).toBeInTheDocument();
    expect(screen.getByText("Request validation failed")).toBeInTheDocument();
    expect(navigation.push).not.toHaveBeenCalled();
  });

  it("reports an unavailable coordinator without losing the form", async () => {
    server.use(http.post(`${BASE}/tasks`, () => errorBody("SERVICE_UNAVAILABLE", "PostgreSQL is unavailable", 503)));
    renderWithClient(<TaskFormView />);
    await userEvent.type(screen.getByLabelText("Name", { exact: true }), "job");
    await userEvent.type(screen.getByLabelText("Image"), "alpine:3");
    await userEvent.click(screen.getByRole("button", { name: "Submit task" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("PostgreSQL is unavailable");
    expect(screen.getByLabelText("Name", { exact: true })).toHaveValue("job");
  });

  it("cancel goes back to the task list", async () => {
    renderWithClient(<TaskFormView />);
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(navigation.push).toHaveBeenCalledWith("/tasks");
  });
});

describe("LogsView", () => {
  it("asks for a task, then reads its logs through the URL", async () => {
    renderWithClient(<LogsView />);
    expect(await screen.findByText("Choose a task above to read its logs.")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Task"), TASK_ID);
    expect(navigation.replace).toHaveBeenCalledWith(`/logs?task=${TASK_ID}`);
    await userEvent.selectOptions(screen.getByLabelText("Task"), "");
    expect(navigation.replace).toHaveBeenLastCalledWith("/logs");
  });

  it("filters lines by level, stream and text", async () => {
    navigation.search = new URLSearchParams({ task: TASK_ID });
    renderWithClient(<LogsView />);
    const log = await screen.findByRole("log");
    expect(log).toHaveTextContent("line 0");
    expect(log).toHaveTextContent("boom");

    await userEvent.selectOptions(screen.getByLabelText("Level"), "error");
    expect(log).not.toHaveTextContent("line 0");
    expect(log).toHaveTextContent("boom");

    await userEvent.selectOptions(screen.getByLabelText("Level"), "");
    await userEvent.selectOptions(screen.getByLabelText("Stream"), "stdout");
    expect(log).not.toHaveTextContent("boom");

    await userEvent.selectOptions(screen.getByLabelText("Stream"), "");
    await userEvent.type(screen.getByLabelText("Search"), "nothing-matches");
    expect(await screen.findByText("No log lines")).toBeInTheDocument();
    expect(screen.getByText(/stream complete/)).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Follow new output"));
  });

  it("tells the user when there are no tasks", async () => {
    server.use(http.get(`${BASE}/tasks`, () => HttpResponse.json(page([]))));
    renderWithClient(<LogsView />);
    expect(await screen.findByText("No tasks yet")).toBeInTheDocument();
  });

  it("keeps a deep-linked task selectable even when it is not in the recent list", async () => {
    navigation.search = new URLSearchParams({ task: "99999999-0000-4000-8000-000000000000" });
    renderWithClient(<LogsView />);
    expect(await screen.findByRole("option", { name: "99999999" })).toBeInTheDocument();
  });

  it("shows an error for logs the coordinator refuses", async () => {
    navigation.search = new URLSearchParams({ task: TASK_ID });
    server.use(http.get(`${BASE}/tasks/:id/logs`, () => errorBody("TASK_NOT_FOUND", "Task not found", 404)));
    renderWithClient(<LogsView />);
    expect(await screen.findByText("Task not found")).toBeInTheDocument();
  });

  it("notes truncated output and a live stream", async () => {
    navigation.search = new URLSearchParams({ task: TASK_ID });
    server.use(http.get(`${BASE}/tasks/:id/logs`, () => HttpResponse.json({ task_id: TASK_ID, attempt: 2, entries: [makeLog(0)], next_after_seq: 0, truncated: true, complete: false })));
    renderWithClient(<LogsView />);
    expect(await screen.findByText(/Attempt 2 · showing 1 of 1 line\(s\) · live · older output was truncated/)).toBeInTheDocument();
  });
});

describe("SchedulerView", () => {
  it("shows status, weights, metrics, history and explains a decision", async () => {
    renderWithClient(<SchedulerView />);
    expect(await screen.findByText("Running")).toBeInTheDocument();
    expect(screen.getByText("Spread")).toBeInTheDocument();
    expect(screen.getByText("2 placed")).toBeInTheDocument();
    expect(screen.getByText("Cpu")).toBeInTheDocument();
    expect(await screen.findByText("Placements succeeded")).toBeInTheDocument();
    expect(screen.getByText(/Insufficient cpu 2/)).toBeInTheDocument();
    expect(await screen.findByRole("figure", { name: /Scheduler activity/ })).toBeInTheDocument();

    await userEvent.click((await screen.findAllByRole("button", { name: /Explain placement of build-image/ }))[0] as HTMLElement);
    const panel = await screen.findByRole("region", { name: "Placement explanation" });
    expect(await within(panel).findByText("worker-1 has the most headroom")).toBeInTheDocument();
    expect(panel).toHaveTextContent("accepted, score 71.5");
    expect(panel).toHaveTextContent("rejected: insufficient_cpu");
    expect(panel).toHaveTextContent("needs 2, has 0.5");
    expect(panel).toHaveTextContent("lowest CPU load among feasible nodes");
    await userEvent.click(within(panel).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("region", { name: "Placement explanation" })).toBeNull();
  });

  it("opens an explanation straight from the URL and shows truncation", async () => {
    navigation.search = new URLSearchParams({ task: TASK_ID });
    server.use(http.get(`${BASE}/scheduler/explanations/:taskId`, () => HttpResponse.json(makeExplanation({ outcome: "unschedulable", selected_hostname: null, explanation: { ...makeExplanation().explanation, truncated: true, reasons: [] } }))));
    renderWithClient(<SchedulerView />);
    const panel = await screen.findByRole("region", { name: "Placement explanation" });
    expect(await within(panel).findByText(/truncated to the most relevant candidates/)).toBeInTheDocument();
    expect(panel).toHaveTextContent("none");
  });

  it("reports when no explanation exists", async () => {
    navigation.search = new URLSearchParams({ task: TASK_ID });
    server.use(http.get(`${BASE}/scheduler/explanations/:taskId`, () => errorBody("EXPLANATION_NOT_FOUND", "No placement decision recorded", 404)));
    renderWithClient(<SchedulerView />);
    expect(await screen.findByText("No placement decision recorded")).toBeInTheDocument();
  });

  it("filters history by outcome", async () => {
    const seen: (string | null)[] = [];
    server.use(
      http.get(`${BASE}/scheduler/history`, ({ request }) => {
        seen.push(new URL(request.url).searchParams.get("outcome"));
        return HttpResponse.json(page([]));
      }),
    );
    renderWithClient(<SchedulerView />);
    expect(await screen.findByText("No placement decisions")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Outcome"), "unschedulable");
    await waitFor(() => expect(seen).toContain("unschedulable"));
  });

  it("shows a disabled scheduler, an idle one and a missing last cycle", async () => {
    server.use(http.get(`${BASE}/scheduler/status`, () => HttpResponse.json(makeStatus({ enabled: false, loop_running: false, last_cycle: null, last_cycle_at: null, failover_enabled: false, require_container_runtime: false }))));
    renderWithClient(<SchedulerView />);
    expect(await screen.findByText("Disabled")).toBeInTheDocument();
    expect(screen.getByText("none yet")).toBeInTheDocument();
    expect(screen.getByText("Not required")).toBeInTheDocument();
    expect(screen.getByText("failover disabled")).toBeInTheDocument();
  });

  it("copes with no metrics yet and no activity", async () => {
    server.use(
      http.get(`${BASE}/scheduler/metrics`, () =>
        HttpResponse.json({ ...(makeStatus() as object), scheduler_requests_total: { total: 0, by_operation: {} }, scheduler_success_total: 0, scheduler_failure_total: 0, node_filter_count: { total: 0, by_code: {}, by_filter: {} }, placement_duration: { count: 0, sum_seconds: 0, avg_seconds: 0, max_seconds: 0, p50_seconds: 0, p95_seconds: 0 }, reschedule_count: 0, candidate_count: { observations: 0, total: 0, last: 0, avg: 0 } }),
      ),
      http.get(`${BASE}/cluster/summary`, () => HttpResponse.json(makeSummary({ activity: [] }))),
    );
    renderWithClient(<SchedulerView />);
    expect(await screen.findByText("none")).toBeInTheDocument();
    expect(await screen.findByText("No scheduling decisions in the last 24 hours.")).toBeInTheDocument();
  });
});

describe("HealthView", () => {
  it("reports a healthy platform", async () => {
    renderWithClient(<HealthView />);
    expect(await screen.findByRole("group", { name: "Coordinator: ok" })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "PostgreSQL: ok" })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Redis: ok" })).toBeInTheDocument();
    expect(await screen.findByRole("group", { name: "Scheduler: ok" })).toBeInTheDocument();
    expect(screen.getByText(/answered in \d+ ms/)).toBeInTheDocument();
    expect(await screen.findByText("Heartbeat every")).toBeInTheDocument();
    expect(screen.getByText("worker-lost")).toBeInTheDocument();
    expect(screen.getByText("No node is overdue.")).toBeInTheDocument();
    expect(screen.getByRole("table", { name: "Recent failures" })).toBeInTheDocument();
  });

  it("shows a database outage and a degraded Redis", async () => {
    server.use(
      http.get(`${BASE}/health`, () => HttpResponse.json({ status: "unavailable", version: "0.1.0", time: iso(), checks: { postgres: "error", redis: "error" } }, { status: 503 })),
    );
    renderWithClient(<HealthView />);
    expect(await screen.findByRole("group", { name: "Coordinator: unavailable" })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "PostgreSQL: error" })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Redis: error" })).toBeInTheDocument();
    expect(screen.getByText(/heartbeats fall back to PostgreSQL/)).toBeInTheDocument();
    expect(screen.getByText("State cannot be read or written.")).toBeInTheDocument();
  });

  it("handles a response without checks, a stopped scheduler and stale nodes", async () => {
    server.use(
      http.get(`${BASE}/health`, () => HttpResponse.json({ status: "ok", version: "0.1.0", time: iso() })),
      http.get(`${BASE}/scheduler/status`, () => HttpResponse.json(makeStatus({ loop_running: false, last_cycle_at: null, last_cycle: null }))),
      http.get(`${BASE}/cluster/summary`, () => HttpResponse.json(makeSummary({ nodes: { total: 1, online: 0, busy: 0, offline: 0, gpu: 0, stale: 1 }, stale_nodes: [makeBrief({ hostname: "quiet-node" })], unresponsive_nodes: [], recovered_nodes: [makeBrief({ hostname: "back-again" })] }))),
    );
    renderWithClient(<HealthView />);
    expect(await screen.findByRole("group", { name: "Scheduler: degraded" })).toBeInTheDocument();
    expect(screen.getByText("The scheduling loop is not running in this process.")).toBeInTheDocument();
    expect(await screen.findByText("quiet-node")).toBeInTheDocument();
    expect(screen.getByText("back-again")).toBeInTheDocument();
    expect(screen.getByText("Every node is reporting.")).toBeInTheDocument();
  });

  it("flags a slow coordinator", async () => {
    server.use(http.get(`${BASE}/health`, async () => { await new Promise((resolve) => setTimeout(resolve, 1100)); return HttpResponse.json({ status: "ok", version: "0.1.0", time: iso(), checks: { postgres: "ok", redis: "ok" } }); }));
    renderWithClient(<HealthView />);
    expect(await screen.findByText(/\(slow\)/, undefined, { timeout: 4000 })).toBeInTheDocument();
  });

  it("shows an error when the coordinator is unreachable", async () => {
    server.use(http.get(`${BASE}/health`, () => HttpResponse.error()));
    renderWithClient(<HealthView />);
    expect(await screen.findByText("Coordinator unreachable")).toBeInTheDocument();
  });
});
