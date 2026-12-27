import type { Metadata } from "next";

import { pageMetadata } from "@/lib/metadata";
import { TaskFormView } from "@/views/task-form-view";

export const metadata: Metadata = pageMetadata(
  "New task",
  "Submit a container or script workload with CPU, RAM, GPU, OS, priority, and retry requirements for intelligent scheduling.",
  "/tasks/new",
);

export default function Page() {
  return <TaskFormView />;
}
