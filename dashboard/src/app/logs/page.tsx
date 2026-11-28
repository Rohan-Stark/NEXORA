import type { Metadata } from "next";
import { Suspense } from "react";

import { LoadingState } from "@/components/states";
import { LogsView } from "@/views/logs-view";

export const metadata: Metadata = { title: "Logs" };

export default function Page() {
  return (
    <Suspense fallback={<LoadingState label="Loading logs" />}>
      <LogsView />
    </Suspense>
  );
}