import type { Metadata } from "next";

import { pageMetadata } from "@/lib/metadata";
import { HealthView } from "@/views/health-view";

export const metadata: Metadata = pageMetadata(
  "Health",
  "Real-time liveness and readiness status of the Nexora coordinator, PostgreSQL database, Redis live state, and scheduler loop.",
  "/health",
);

export default function Page() {
  return <HealthView />;
}
