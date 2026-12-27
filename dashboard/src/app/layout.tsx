import type { Metadata } from "next";
import type { ReactNode } from "react";

import "./globals.css";
import { AppShell } from "@/components/app-shell";
import { ErrorBoundary } from "@/components/states";
import { siteUrl } from "@/lib/metadata";
import { Providers } from "./providers";

export const metadata: Metadata = {
  metadataBase: siteUrl(),
  title: { default: "Nexora", template: "%s · Nexora" },
  description:
    "Operations console for the Nexora distributed compute orchestrator: connect devices, schedule workloads by live capacity, inspect placement explanations, and stream logs.",
  openGraph: {
    title: "Nexora — Distributed Compute Orchestrator",
    description:
      "Connect Windows, Linux, and macOS machines into one explainable compute fabric with live telemetry, task scheduling, and failover.",
    type: "website",
    siteName: "Nexora",
  },
  twitter: {
    card: "summary_large_image",
    title: "Nexora — Distributed Compute Orchestrator",
    description:
      "Connect Windows, Linux, and macOS machines into one explainable compute fabric with live telemetry, task scheduling, and failover.",
  },
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <Providers>
          <AppShell>
            <ErrorBoundary>{children}</ErrorBoundary>
          </AppShell>
        </Providers>
      </body>
    </html>
  );
}
