import type { Metadata } from "next";

import { NodesView } from "@/views/nodes-view";

export const metadata: Metadata = { title: "Nodes" };

export default function Page() {
  return <NodesView />;
}