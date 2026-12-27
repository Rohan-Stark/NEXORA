import type { Metadata } from "next";

import { pageMetadata } from "@/lib/metadata";
import { TaskDetailView } from "@/views/task-detail-view";

export const metadata: Metadata = pageMetadata(
  "Task Detail",
  "Inspect task execution status, placement explanation, container metadata, exit code, and live streamed logs.",
  "/tasks",
);

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <TaskDetailView id={id} />;
}
