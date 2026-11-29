"use client";

import { Component, type ErrorInfo, type ReactNode } from "react";
import { AlertTriangle, Inbox, RefreshCw } from "lucide-react";
import type { UseQueryResult } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError, toApiError } from "@/services/api";

export function LoadingState({ label = "Loading", rows = 4 }: { label?: string; rows?: number }) {
  return (
    <div role="status" aria-busy="true" aria-live="polite" className="space-y-2">
      <span className="sr-only">{label}...</span>
      {Array.from({ length: rows }, (_, index) => (
        <Skeleton key={index} className="h-9 w-full" />
      ))}
    </div>
  );
}

export function EmptyState({
  title,
  description,
  action,
}: {
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center gap-2 rounded-lg border border-dashed p-8 text-center">
      <Inbox aria-hidden="true" className="size-6 text-muted-foreground" />
      <p className="font-medium">{title}</p>
      {description ? <p className="max-w-md text-sm text-muted-foreground">{description}</p> : null}
      {action}
    </div>
  );
}

export function describeError(error: ApiError): { title: string; advice: string } {
  switch (error.code) {
    case "DASHBOARD_NOT_CONFIGURED":
      return { title: "Dashboard is not configured", advice: "Set NEXORA_COORDINATOR_URL and NEXORA_OPERATOR_TOKEN on the dashboard server." };
    case "COORDINATOR_UNREACHABLE":
    case "NETWORK_ERROR":
      return { title: "Coordinator unreachable", advice: "Check that the coordinator is running and that the dashboard server can reach it." };
    case "COORDINATOR_TIMEOUT":
    case "TIMEOUT":
      return { title: "The coordinator is too slow to answer", advice: "It may be overloaded. The page retries automatically." };
    case "CONTRACT_MISMATCH":
      return { title: "Unexpected response from the coordinator", advice: "The dashboard and coordinator versions may not match." };
    case "AUTHENTICATION_REQUIRED":
    case "INVALID_TOKEN":
      return { title: "The operator token was rejected", advice: "Check NEXORA_OPERATOR_TOKEN on the dashboard server." };
    default:
      break;
  }
  if (error.status === 401 || error.status === 403) {
    return { title: "Access was refused", advice: "Check NEXORA_OPERATOR_TOKEN on the dashboard server." };
  }
  if (error.status === 404) return { title: "Not found", advice: "It may have been removed, or the identifier is wrong." };
  if (error.status === 503) return { title: "The coordinator is degraded", advice: "A dependency (PostgreSQL) is unavailable. Retrying automatically." };
  return { title: "Something went wrong", advice: "Retry; if it persists, quote the correlation id when reporting it." };
}

export function ErrorState({ error, onRetry, compact = false }: { error: unknown; onRetry?: () => void; compact?: boolean }) {
  const apiError = toApiError(error);
  const { title, advice } = describeError(apiError);
  return (
    <div role="alert" className="flex flex-col gap-2 rounded-lg border border-destructive/40 bg-destructive/10 p-4 text-sm">
      <div className="flex items-center gap-2 font-medium text-destructive">
        <AlertTriangle aria-hidden="true" className="size-4" />
        {title}
      </div>
      <p>{apiError.message}</p>
      {compact ? null : <p className="text-muted-foreground">{advice}</p>}
      <p className="text-xs text-muted-foreground">
        {apiError.code}
        {apiError.status ? ` · HTTP ${apiError.status}` : ""}
        {apiError.correlationId ? ` · correlation ${apiError.correlationId}` : ""}
      </p>
      {onRetry ? (
        <div>
          <Button variant="outline" size="sm" onClick={onRetry}>
            <RefreshCw aria-hidden="true" /> Retry
          </Button>
        </div>
      ) : null}
    </div>
  );
}

/** Renders the right state for a query: loading, error (with retry), or the data. */
export function QueryView<T>({
  query,
  children,
  label,
  rows,
}: {
  query: Pick<UseQueryResult<T>, "data" | "error" | "isPending" | "isError" | "refetch">;
  children: (data: T) => ReactNode;
  label?: string;
  rows?: number;
}) {
  if (query.data !== undefined) {
    return (
      <>
        {query.isError ? <ErrorState error={query.error} onRetry={() => void query.refetch()} compact /> : null}
        {children(query.data)}
      </>
    );
  }
  if (query.isError) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />;
  return <LoadingState label={label} rows={rows} />;
}

interface BoundaryProps {
  children: ReactNode;
  fallback?: (error: Error, reset: () => void) => ReactNode;
}

/** Keeps one broken widget from taking the whole page down. */
export class ErrorBoundary extends Component<BoundaryProps, { error: Error | null }> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("UI error boundary caught", error, info.componentStack);
  }

  reset = () => this.setState({ error: null });

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    if (this.props.fallback) return this.props.fallback(error, this.reset);
    return (
      <div role="alert" className="rounded-lg border border-destructive/40 bg-destructive/10 p-4 text-sm">
        <p className="font-medium text-destructive">This section failed to render.</p>
        <p className="text-muted-foreground">{error.message}</p>
        <Button variant="outline" size="sm" className="mt-2" onClick={this.reset}>
          Try again
        </Button>
      </div>
    );
  }
}
