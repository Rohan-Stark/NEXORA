import type { Metadata } from "next";
import { Suspense } from "react";

import { LoadingState } from "@/components/states";
import { SchedulerView } from "@/views/scheduler-view";

export const metadata: Metadata = { title: "Scheduler" };

export default function Page() {
  return (
    <Suspense fallback={<LoadingState label="Loading scheduler" />}>
      <SchedulerView />
    </Suspense>
  );
}