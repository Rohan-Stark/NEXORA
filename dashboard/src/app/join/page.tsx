import type { Metadata } from "next";

import { JoinView } from "@/views/join-view";

export const metadata: Metadata = { title: "Join Cluster" };

export default async function JoinPage({
  searchParams,
}: {
  searchParams: Promise<{ code?: string }>;
}) {
  const params = await searchParams;
  return <JoinView initialCode={params.code ?? ""} />;
}
