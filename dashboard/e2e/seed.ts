/**
 * Seeds the real coordinator through its public API: nodes register and send heartbeats, tasks are submitted,
 * placed by the real scheduler, started, logged and finished with the same calls an agent makes.
 * Nothing is mocked: the dashboard then renders exactly what the coordinator reports.
 */
import { randomUUID } from "node:crypto";
import { writeFileSync } from "node:fs";
import path from "node:path";

export const COORDINATOR_URL = process.env.E2E_COORDINATOR_URL ?? "http://127.0.0.1:18000";
export const JOIN_TOKEN = "dmj_" + "e2ejoin".repeat(6);
export const OPERATOR_TOKEN = "dmo_" + "e2eoper".repeat(6);
export const SEED_FILE = path.join(__dirname, ".seed.json");

export interface SeedNode {
  key: string;
  id: string;
  token: string;
  session: string;
  hostname: string;
  cpu: number;
  ram: number;
  sequence: number;
}

export interface SeedTask {
  key: string;
  id: string;
  name: string;
  nodeKey: string | null;
}

export interface SeedState {
  nodes: Record<string, SeedNode>;
  tasks: Record<string, SeedTask>;
}

async function call<T>(method: string, route: string, token: string, body?: unknown, headers: Record<string, string> = {}): Promise<T> {
  const response = await fetch(`${COORDINATOR_URL}${route}`, {
    method,
    headers: { authorization: `Bearer ${token}`, "content-type": "application/json", ...headers },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await response.text();
  if (!response.ok) throw new Error(`${method} ${route} -> ${response.status}: ${text}`);
  return (text ? JSON.parse(text) : null) as T;
}

async function registerNode(key: string, spec: { hostname: string; os: string; cpuCores: number; ramMib: number; gpu?: string; cpu: number; ram: number; ip: string }): Promise<SeedNode> {
  const registered = await call<{ node: { id: string }; node_token: string }>("POST", "/nodes/register", JOIN_TOKEN, {
    machine_id: `e2e-machine-${key}-${randomUUID().slice(0, 8)}`,
    hostname: spec.hostname,
    ip_address: spec.ip,
    os_type: spec.os,
    os_version: "e2e",
    arch: "x86_64",
    cpu_cores: spec.cpuCores,
    ram_total_mib: spec.ramMib,
    gpu_present: spec.gpu !== undefined,
    gpu_model: spec.gpu ?? null,
    docker_available: true,
    agent_version: "0.1.0",
  });
  return {
    key,
    id: registered.node.id,
    token: registered.node_token,
    session: randomUUID(),
    hostname: spec.hostname,
    cpu: spec.cpu,
    ram: spec.ram,
    sequence: 0,
  };
}

export async function heartbeat(node: SeedNode, activeTasks: { task_id: string; attempt: number }[] = []): Promise<void> {
  node.sequence += 1;
  await call("POST", "/nodes/heartbeat", node.token, {
    node_id: node.id,
    session_id: node.session,
    sequence: node.sequence,
    cpu_usage_percent: node.cpu,
    ram_usage_percent: node.ram,
    gpu_usage_percent: null,
    disk_usage_percent: 40,
    docker_available: true,
    active_tasks: activeTasks,
  });
}

async function submit(name: string, resources: Record<string, unknown>, extra: Record<string, unknown> = {}): Promise<string> {
  const task = await call<{ id: string }>(
    "POST",
    "/tasks",
    OPERATOR_TOKEN,
    {
      name,
      image: "python:3.12-alpine",
      command: ["python", "-c", "print('seeded')"],
      required_resources: resources,
      timeout_seconds: 600,
      ...extra,
    },
    { "Idempotency-Key": randomUUID() },
  );
  return task.id;
}

async function waitFor<T>(description: string, probe: () => Promise<T | null>, timeoutMs = 30_000): Promise<T> {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    const value = await probe();
    if (value !== null) return value;
    if (Date.now() > deadline) throw new Error(`Timed out waiting for ${description}`);
    await new Promise((resolve) => setTimeout(resolve, 400));
  }
}

async function placedOn(taskId: string): Promise<string | null> {
  const task = await call<{ assigned_node_id: string | null; status: string }>("GET", `/tasks/${taskId}`, OPERATOR_TOKEN);
  return task.status === "assigned" ? task.assigned_node_id : null;
}

async function pushLogs(node: SeedNode, taskId: string, lines: { level: string; stream: string; message: string }[]): Promise<void> {
  const base = Date.now() - lines.length * 1000;
  await call("POST", `/tasks/${taskId}/logs`, node.token, {
    attempt: 1,
    entries: lines.map((line, index) => ({ seq: index, timestamp: new Date(base + index * 1000).toISOString(), ...line })),
  });
}

export interface Seeded {
  state: SeedState;
  stop: () => void;
}

export async function seedCluster(): Promise<Seeded> {
  const nodes: Record<string, SeedNode> = {
    alpha: await registerNode("alpha", { hostname: "e2e-alpha", os: "linux", cpuCores: 8, ramMib: 16384, cpu: 22, ram: 41, ip: "10.20.0.11" }),
    beta: await registerNode("beta", { hostname: "e2e-beta", os: "linux", cpuCores: 16, ramMib: 32768, gpu: "NVIDIA L4", cpu: 55, ram: 63, ip: "10.20.0.12" }),
    gamma: await registerNode("gamma", { hostname: "e2e-gamma", os: "macos", cpuCores: 10, ramMib: 24576, cpu: 91, ram: 78, ip: "10.20.0.13" }),
  };
  for (const node of Object.values(nodes)) await heartbeat(node);

  const nodeById = (id: string): SeedNode => {
    const found = Object.values(nodes).find((node) => node.id === id);
    if (!found) throw new Error(`Unknown node ${id}`);
    return found;
  };

  // Placement-constrained tasks make the destination deterministic: GPU work can only go to beta, macOS work to gamma.
  const gpuId = await submit("e2e-gpu-train", { cpu_cores: 2, memory_mib: 2048, gpu: true }, { priority: 80 });
  const macId = await submit("e2e-mac-build", { cpu_cores: 1, memory_mib: 1024, os_type: "macos" });
  const failId = await submit("e2e-fails", { cpu_cores: 1, memory_mib: 512, os_type: "macos" });
  const stuckId = await submit("e2e-unschedulable", { cpu_cores: 500, memory_mib: 512 });

  const placements = {
    gpu: nodeById(await waitFor("gpu task placement", () => placedOn(gpuId))),
    mac: nodeById(await waitFor("mac task placement", () => placedOn(macId))),
    fail: nodeById(await waitFor("failing task placement", () => placedOn(failId))),
  };

  // The agent's side of the contract, over the same API an agent uses.
  const finish = (node: SeedNode, taskId: string, body: Record<string, unknown>) => call("POST", `/tasks/${taskId}/result`, node.token, body);
  await call("POST", `/tasks/${gpuId}/started`, placements.gpu.token, { attempt: 1, container_id: "e2e-gpu" });
  await pushLogs(placements.gpu, gpuId, [
    { level: "info", stream: "system", message: "container started" },
    { level: "info", stream: "stdout", message: "epoch 1/3 loss=0.91" },
    { level: "info", stream: "stdout", message: "epoch 3/3 loss=0.27" },
  ]);
  await finish(placements.gpu, gpuId, { attempt: 1, termination_reason: "exited", exit_code: 0, duration_seconds: 42.5, output_bytes: 2048 });

  // a node's GPU is exclusive, so the long-running GPU task is submitted once the first one has released it
  const runningId = await submit("e2e-running", { cpu_cores: 1, memory_mib: 512, gpu: true, gpu_model: "NVIDIA L4" });
  const runningNode = nodeById(await waitFor("running task placement", () => placedOn(runningId)));

  await call("POST", `/tasks/${macId}/started`, placements.mac.token, { attempt: 1, container_id: "e2e-mac" });
  await finish(placements.mac, macId, { attempt: 1, termination_reason: "exited", exit_code: 0, duration_seconds: 7.25 });

  await call("POST", `/tasks/${failId}/started`, placements.fail.token, { attempt: 1, container_id: "e2e-fail" });
  await pushLogs(placements.fail, failId, [
    { level: "info", stream: "stdout", message: "compiling module" },
    { level: "error", stream: "stderr", message: "Traceback: ZeroDivisionError: division by zero" },
  ]);
  await finish(placements.fail, failId, {
    attempt: 1,
    termination_reason: "exited",
    exit_code: 1,
    duration_seconds: 3.1,
    error_message: "process exited with code 1",
  });

  await call("POST", `/tasks/${runningId}/started`, runningNode.token, { attempt: 1, container_id: "e2e-running" });
  await pushLogs(runningNode, runningId, [
    { level: "info", stream: "system", message: "container started" },
    { level: "info", stream: "stdout", message: "serving requests" },
  ]);

  await waitFor("unschedulable decision", async () => {
    const history = await call<{ items: { task_id: string; outcome: string }[] }>("GET", `/scheduler/history?task_id=${stuckId}`, OPERATOR_TOKEN);
    return history.items.some((item) => item.outcome === "unschedulable") ? true : null;
  });

  const state: SeedState = {
    nodes,
    tasks: {
      gpu: { key: "gpu", id: gpuId, name: "e2e-gpu-train", nodeKey: placements.gpu.key },
      mac: { key: "mac", id: macId, name: "e2e-mac-build", nodeKey: placements.mac.key },
      fail: { key: "fail", id: failId, name: "e2e-fails", nodeKey: placements.fail.key },
      running: { key: "running", id: runningId, name: "e2e-running", nodeKey: runningNode.key },
      stuck: { key: "stuck", id: stuckId, name: "e2e-unschedulable", nodeKey: null },
    },
  };
  writeFileSync(SEED_FILE, JSON.stringify(state, null, 2));

  // Keep every node alive for the whole run; the running task is reported as active so it is not declared lost.
  const timer = setInterval(() => {
    for (const node of Object.values(nodes)) {
      const active = node.id === runningNode.id ? [{ task_id: runningId, attempt: 1 }] : [];
      heartbeat(node, active).catch(() => undefined);
    }
  }, 3000);
  return { state, stop: () => clearInterval(timer) };
}
