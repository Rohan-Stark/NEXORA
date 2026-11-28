import type { Metadata } from "next";

import { TaskFormView } from "@/views/task-form-view";

export const metadata: Metadata = { title: "New task" };

export default function Page() {
  return <TaskFormView />;
}