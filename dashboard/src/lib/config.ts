const DEFAULT_REFRESH_MS = 5000;
const MIN_REFRESH_MS = 1000;

/** Polling interval for live data. Configurable through NEXT_PUBLIC_REFRESH_INTERVAL_MS. */
export function refreshIntervalMs(raw: string | undefined = process.env.NEXT_PUBLIC_REFRESH_INTERVAL_MS): number {
  const parsed = Number(raw);
  if (!raw || !Number.isFinite(parsed)) return DEFAULT_REFRESH_MS;
  return Math.max(MIN_REFRESH_MS, Math.round(parsed));
}

export const REFRESH_INTERVAL_MS = refreshIntervalMs();

/** Base URL of the same-origin proxy that adds the operator token on the server. */
export const API_BASE_URL = "/api/coordinator";
export const REQUEST_TIMEOUT_MS = 15_000;
export const PAGE_SIZE = 50;
