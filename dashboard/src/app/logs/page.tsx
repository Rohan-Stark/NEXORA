import type { Metadata } from "next";
import { Suspense } from "react";

import { LoadingState } from "@/components/states";
import { pageMetadata } from "@/lib/metadata";
import { LogsView } from "@/views/logs-view";

export const metadata: Metadata = pageMetadata(
  "Logs",
  "Live-tail and filter stdout, stderr, and system log streams from tasks running across connected Nexora nodes.",
  "/logs",
);

export default function Page() {
  return (
    <Suspense fallback={<LoadingState label="Loading logs" />}>
      <LogsView />
    </Suspense>
  );
}
