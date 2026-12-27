import type { Metadata } from "next";
import { Suspense } from "react";

import { LoadingState } from "@/components/states";
import { pageMetadata } from "@/lib/metadata";
import { SchedulerView } from "@/views/scheduler-view";

export const metadata: Metadata = pageMetadata(
  "Scheduler",
  "Explore placement history, scoring weights, filter rejection reasons, strategy status, and explainable scheduling decisions.",
  "/scheduler",
);

export default function Page() {
  return (
    <Suspense fallback={<LoadingState label="Loading scheduler" />}>
      <SchedulerView />
    </Suspense>
  );
}
