import { ImageResponse } from "next/og";

export const runtime = "edge";
export const alt = "Nexora — Distributed Compute Orchestrator";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

export default function OpenGraphImage() {
  return new ImageResponse(
    (
      <div
        style={{
          width: "100%",
          height: "100%",
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
          padding: "72px",
          background: "linear-gradient(135deg, #0d1320 0%, #111b31 52%, #152b55 100%)",
          color: "#edf2fa",
          fontFamily: "system-ui, -apple-system, sans-serif",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: "18px" }}>
          <div
            style={{
              width: "52px",
              height: "52px",
              borderRadius: "12px",
              background: "#2563eb",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              fontSize: "28px",
              fontWeight: 700,
              color: "#ffffff",
            }}
          >
            N
          </div>
          <span style={{ fontSize: "30px", fontWeight: 700, letterSpacing: "-0.02em" }}>Nexora</span>
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: "20px", maxWidth: "920px" }}>
          <div style={{ fontSize: "64px", fontWeight: 700, lineHeight: 1.08, letterSpacing: "-0.03em" }}>
            Distributed Compute Orchestrator
          </div>
          <div style={{ fontSize: "28px", color: "#a5b4cf", lineHeight: 1.4 }}>
            Connect Windows, Linux, and macOS devices with one-time invites, schedule tasks by live capacity, and explain every placement.
          </div>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: "24px", fontSize: "20px", color: "#93c5fd" }}>
          <span>● Explainable Scheduling</span>
          <span>● Single-Use Device Invites</span>
          <span>● Hardened Execution</span>
        </div>
      </div>
    ),
    size,
  );
}
