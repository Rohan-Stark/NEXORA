import type { Metadata } from "next";

import { HealthView } from "@/views/health-view";

export const metadata: Metadata = { title: "Health" };

export default function Page() {
  return <HealthView />;
}