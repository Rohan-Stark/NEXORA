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
    <div className="flex items-center gap-2 text-xs text-muted-foreground" aria-live="polite">
      <Activity aria-hidden="true" className="size-3.5" />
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
      <div className="flex min-h-screen flex-col bg-background">
        <header className="flex h-14 items-center justify-between gap-4 border-b bg-card px-4 md:px-6">
          <div className="flex items-center gap-2 font-semibold">
            <Network aria-hidden="true" className="size-5 text-primary" />
            Nexora · Join Cluster
          </div>
          <Link href="/dashboard" className="text-xs text-muted-foreground hover:text-foreground">
            Operations console →
          </Link>
        </header>
        <main id="main" tabIndex={-1} className="mx-auto w-full max-w-3xl flex-1 space-y-6 p-4 md:p-8">
          {children}
        </main>
      </div>
    );
  }
  return (
    <div className="flex min-h-screen">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-2 focus:top-2 focus:z-50 focus:rounded-md focus:bg-primary focus:px-3 focus:py-2 focus:text-primary-foreground"
      >
        Skip to content
      </a>
      <aside className="hidden w-56 shrink-0 border-r bg-card md:block">
        <div className="flex h-14 items-center gap-2 border-b px-4 font-semibold">
          <Network aria-hidden="true" className="size-5 text-primary" />
          Nexora
        </div>
        <nav aria-label="Main" className="p-2">
          <ul className="space-y-1">
            {NAV_ITEMS.map(({ href, label, icon: Icon }) => {
              const active = isActive(pathname, href);
              return (
                <li key={href}>
                  <Link
                    href={href}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      "flex items-center gap-2 rounded-md px-3 py-2 text-sm font-medium transition-colors hover:bg-accent",
                      active && "bg-accent text-accent-foreground",
                    )}
                  >
                    <Icon aria-hidden="true" className="size-4" />
                    {label}
                  </Link>
                </li>
              );
            })}
          </ul>
        </nav>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 items-center justify-between gap-4 border-b bg-card px-4">
          <nav aria-label="Main (compact)" className="flex gap-1 md:hidden">
            {NAV_ITEMS.map(({ href, label }) => (
              <Link
                key={href}
                href={href}
                aria-current={isActive(pathname, href) ? "page" : undefined}
                className={cn("rounded-md px-2 py-1 text-xs", isActive(pathname, href) && "bg-accent font-medium")}
              >
                {label}
              </Link>
            ))}
          </nav>
          <span className="hidden text-sm text-muted-foreground md:inline">Operations console</span>
          <ConnectionIndicator />
        </header>
        <main id="main" tabIndex={-1} className="flex-1 space-y-6 p-4 md:p-6">
          {children}
        </main>
      </div>
    </div>
  );
}
