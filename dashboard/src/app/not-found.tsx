import Link from "next/link";

import { EmptyState } from "@/components/states";
import { buttonVariants } from "@/components/ui/button";

export default function NotFound() {
  return (
    <EmptyState
      title="Page not found"
      description="This page does not exist."
      action={
        <Link href="/dashboard" className={buttonVariants({ variant: "outline", size: "sm" })}>
          Back to the dashboard
        </Link>
      }
    />
  );
}
