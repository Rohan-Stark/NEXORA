import type { Metadata } from "next";

import { pageMetadata } from "@/lib/metadata";
import { DashboardView } from "@/views/dashboard-view";

export const metadata: Metadata = pageMetadata(
  "Dashboard",
  "Live cluster overview: online nodes, CPU and memory capacity, task throughput, recent executions, and scheduler health.",
  "/dashboard",
);

export default function Page() {
  return <DashboardView />;
}
