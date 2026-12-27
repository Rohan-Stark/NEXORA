import type { Metadata } from "next";

import { pageMetadata } from "@/lib/metadata";
import { NodeDetailView } from "@/views/node-detail-view";

export const metadata: Metadata = pageMetadata(
  "Node Detail",
  "Hardware specifications, live utilization history, reserved capacity, and active tasks for a Nexora worker node.",
  "/nodes",
);

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <NodeDetailView id={id} />;
}
