// Captures the README / demo screenshots from a running dev cluster:
//   python scripts/dev_cluster.py --engine local --simulated-nodes 3     (in another terminal)
//   OPERATOR_TOKEN=... node scripts/capture-screenshots.mjs
// It submits a small, varied set of tasks through the public API, waits for them to settle, then photographs the pages.
import { mkdir } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "@playwright/test";

const API = process.env.COORDINATOR_URL ?? "http://127.0.0.1:8000";
const UI = process.env.DASHBOARD_URL ?? "http://127.0.0.1:3000";
const TOKEN = process.env.OPERATOR_TOKEN;
if (!TOKEN) throw new Error("set OPERATOR_TOKEN to the operator token printed by dev_cluster.py");
const OUT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../docs/images");

const headers = { Authorization: `Bearer ${TOKEN}`, "Content-Type": "application/json" };
const small = { cpu_cores: 0.1, memory_mib: 16 };

async function submit(name, body) {
  const response = await fetch(`${API}/tasks`, {
    method: "POST",
    headers: { ...headers, "Idempotency-Key": `shots-${name}-${Date.now()}` },
    body: JSON.stringify({ name, image: "python:3.12-alpine", ...body }),
  });
  if (!response.ok) throw new Error(`submit ${name}: ${response.status} ${await response.text()}`);
  return (await response.json()).id;
}

async function status(id) {
  return (await (await fetch(`${API}/tasks/${id}`, { headers })).json()).status;
}

const ids = {
  gpu: await submit("train-resnet-gpu", { command: ["python", "-c", "print('training')"], required_resources: { ...small, gpu: true }, priority: 80 }),
  mac: await submit("build-macos-bundle", { command: ["python", "-c", "print('building')"], required_resources: { ...small, os_type: "macos" } }),
  win: await submit("windows-installer-test", { command: ["python", "-c", "print('installing')"], required_resources: { ...small, os_type: "windows" } }),
  etl: await submit("nightly-etl", { command: ["python", "-c", "print('rows: 1204')"], required_resources: small }),
  big: await submit("oversized-simulation", { command: ["python", "-c", "print('never runs')"], required_resources: { cpu_cores: 64, memory_mib: 1_000_000 } }),
};

const deadline = Date.now() + 120_000;
for (const key of ["gpu", "mac", "win", "etl"]) {
  while (!["success", "failed"].includes(await status(ids[key]))) {
    if (Date.now() > deadline) throw new Error(`${key} did not finish`);
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
}

await mkdir(OUT, { recursive: true });
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
const shots = [
  ["dashboard-overview", "/dashboard"],
  ["nodes", "/nodes"],
  ["tasks", "/tasks"],
  ["task-detail", `/tasks/${ids.gpu}`],
  ["scheduler-explanation", "/scheduler"],
];
for (const [name, route] of shots) {
  await page.goto(`${UI}${route}`);
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(6000); // the console polls; give the first data (and the charts) time to arrive
  await page.screenshot({ path: path.join(OUT, `${name}.png`), fullPage: false });
  console.log("captured", name);
}
await browser.close();
console.log("task ids", JSON.stringify(ids));
