import type { Metadata } from "next";

import { pageMetadata } from "@/lib/metadata";
import { TasksView } from "@/views/tasks-view";

export const metadata: Metadata = pageMetadata(
  "Tasks",
  "Browse queued, assigned, running, succeeded, and failed workloads across the Nexora distributed compute fabric.",
  "/tasks",
);

export default function Page() {
  return <TasksView />;
}
