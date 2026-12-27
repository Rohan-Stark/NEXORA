"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";
import { Activity, FileText, HeartPulse, LayoutDashboard, ListChecks, Network, Server } from "lucide-react";

import { StatusBadge } from "@/components/status-badge";
import { useHealth } from "@/hooks/queries";
import { REFRESH_INTERVAL_MS } from "@/lib/config";
import { cn } from "@/lib/utils";

export const NAV_ITEMS = [
  { href: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
  { href: "/nodes", label: "Nodes", icon: Server },
  { href: "/tasks", label: "Tasks", icon: ListChecks },
  { href: "/logs", label: "Logs", icon: FileText },
  { href: "/scheduler", label: "Scheduler", icon: Network },
  { href: "/health", label: "Health", icon: HeartPulse },
] as const;

export function isActive(pathname: string, href: string): boolean {
  return pathname === href || pathname.startsWith(`${href}/`);
}

function ConnectionIndicator() {
  const health = useHealth();
  const status = health.data?.status ?? (health.isError ? "unavailable" : null);
  return (
    <div className="flex shrink-0 items-center gap-2 whitespace-nowrap text-xs text-muted-foreground" aria-live="polite">
      <Activity aria-hidden="true" className="size-3.5 shrink-0" />
      <span>Coordinator</span>
      {status ? <StatusBadge kind="health" status={status} /> : <span>checking...</span>}
      <span className="hidden lg:inline">· refresh {Math.round(REFRESH_INTERVAL_MS / 1000)}s</span>
    </div>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  if (pathname === "/join" || pathname.startsWith("/join/")) {
    return (
      <div className="flex min-h-dvh flex-col bg-background">
        <header className="sticky top-0 z-20 border-b bg-card/95 backdrop-blur">
          <div className="mx-auto flex h-14 w-full max-w-3xl items-center justify-between gap-4 px-4 md:px-6">
            <div className="flex items-center gap-2 whitespace-nowrap font-semibold">
              <Network aria-hidden="true" className="size-5 shrink-0 text-primary" />
              <span>Nexora · Join Cluster</span>
            </div>
            <Link
              href="/dashboard"
              className="whitespace-nowrap text-xs font-medium text-muted-foreground transition-colors hover:text-foreground"
            >
              Operations console →
            </Link>
          </div>
        </header>
        <main id="main" tabIndex={-1} className="mx-auto w-full max-w-3xl flex-1 space-y-6 px-4 py-6 md:px-6 md:py-8">
          {children}
        </main>
        <footer className="border-t py-4">
          <div className="mx-auto flex w-full max-w-3xl items-center justify-between px-4 text-xs text-muted-foreground md:px-6">
            <span className="whitespace-nowrap">Nexora Compute Fabric</span>
            <span className="whitespace-nowrap font-mono">v0.7.0</span>
          </div>
        </footer>
      </div>
    );
  }
  return (
    <div className="flex min-h-dvh bg-background">
      <a
        href="#main"
        className="sr-only whitespace-nowrap focus:not-sr-only focus:fixed focus:left-2 focus:top-2 focus:z-50 focus:rounded-md focus:bg-primary focus:px-3 focus:py-2 focus:text-primary-foreground"
      >
        Skip to content
      </a>
      <aside className="sticky top-0 hidden h-dvh w-56 shrink-0 flex-col border-r bg-card md:flex">
        <div className="flex h-14 items-center gap-2 whitespace-nowrap border-b px-4 font-semibold">
          <Network aria-hidden="true" className="size-5 shrink-0 text-primary" />
          Nexora
        </div>
        <nav aria-label="Main" className="flex-1 p-2">
          <ul className="space-y-1">
            {NAV_ITEMS.map(({ href, label, icon: Icon }) => {
              const active = isActive(pathname, href);
              return (
                <li key={href}>
                  <Link
                    href={href}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      "flex items-center gap-2 whitespace-nowrap rounded-md px-3 py-2 text-sm font-medium transition-colors hover:bg-accent",
                      active && "bg-accent text-accent-foreground",
                    )}
                  >
                    <Icon aria-hidden="true" className="size-4 shrink-0" />
                    {label}
                  </Link>
                </li>
              );
            })}
          </ul>
        </nav>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 border-b bg-card/95 backdrop-blur">
          <div className="mx-auto flex h-14 w-full max-w-7xl items-center justify-between gap-3 px-4 md:px-6">
            <nav aria-label="Main (compact)" className="flex min-w-0 gap-1 overflow-x-auto md:hidden">
              {NAV_ITEMS.map(({ href, label }) => (
                <Link
                  key={href}
                  href={href}
                  aria-current={isActive(pathname, href) ? "page" : undefined}
                  className={cn(
                    "shrink-0 whitespace-nowrap rounded-md px-2 py-1 text-xs font-medium",
                    isActive(pathname, href) && "bg-accent text-accent-foreground",
                  )}
                >
                  {label}
                </Link>
              ))}
            </nav>
            <span className="hidden whitespace-nowrap text-sm font-medium text-muted-foreground md:inline">
              Operations console
            </span>
            <ConnectionIndicator />
          </div>
        </header>
        <main id="main" tabIndex={-1} className="mx-auto w-full max-w-7xl flex-1 space-y-6 px-4 py-4 md:px-6 md:py-6">
          {children}
        </main>
        <footer className="border-t">
          <div className="mx-auto flex w-full max-w-7xl items-center justify-between gap-4 px-4 py-3 text-xs text-muted-foreground md:px-6">
            <span className="whitespace-nowrap">Nexora Distributed Compute Orchestrator</span>
            <span className="whitespace-nowrap font-mono">v0.7.0</span>
          </div>
        </footer>
      </div>
    </div>
  );
}
