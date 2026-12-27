import type { Metadata } from "next";

const DEFAULT_SITE_URL = "http://127.0.0.1:3000";

export function siteUrl(): URL {
  const raw = process.env.NEXT_PUBLIC_APP_URL?.trim();
  if (!raw) return new URL(DEFAULT_SITE_URL);
  try {
    return new URL(raw);
  } catch {
    return new URL(DEFAULT_SITE_URL);
  }
}

export function pageMetadata(title: string, description: string, path: string): Metadata {
  const canonical = path.startsWith("/") ? path : `/${path}`;
  return {
    title,
    description,
    alternates: { canonical },
    openGraph: {
      title: `${title} · Nexora`,
      description,
      type: "website",
      url: canonical,
      siteName: "Nexora",
    },
    twitter: {
      card: "summary_large_image",
      title: `${title} · Nexora`,
      description,
    },
  };
}
