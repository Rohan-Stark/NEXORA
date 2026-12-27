import type { Metadata } from "next";

import { pageMetadata } from "@/lib/metadata";
import { JoinView } from "@/views/join-view";

export const metadata: Metadata = pageMetadata(
  "Join Cluster",
  "Announce your laptop to a nearby Nexora coordinator, view incoming connect invites live, and pair with a single-use ticket.",
  "/join",
);

export default async function JoinPage({
  searchParams,
}: {
  searchParams: Promise<{ code?: string }>;
}) {
  const params = await searchParams;
  return <JoinView initialCode={params.code ?? ""} />;
}
