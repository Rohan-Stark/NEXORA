import type { Metadata } from "next";

import { pageMetadata } from "@/lib/metadata";
import { NodesView } from "@/views/nodes-view";

export const metadata: Metadata = pageMetadata(
  "Nodes",
  "Manage registered compute nodes, inspect live hardware metrics, view waiting nearby devices, and send single-use connect invites.",
  "/nodes",
);

export default function Page() {
  return <NodesView />;
}
