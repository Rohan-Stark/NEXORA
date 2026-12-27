import html
import socket
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse

from nexora_coordinator.dependencies.auth import ContainerDep
from nexora_coordinator.schemas.health import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/", include_in_schema=False)
async def root(request: Request, container: ContainerDep) -> Response:
    """Friendly landing page for browsers and metadata for API clients."""
    report = await container.health.report("live")
    if "text/html" in request.headers.get("accept", "").lower():
        host = html.escape(request.url.hostname or "127.0.0.1")
        version = html.escape(report.version)
        status = html.escape(report.status)
        dashboard_url = f"http://{host}:3000/dashboard"
        join_url = f"http://{host}:3000/join"
        body = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Nexora Coordinator</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; background: #0b0f17; color: #e5e7eb; margin: 0; padding: 2rem; }}
    .card {{ max-width: 640px; margin: 2rem auto; background: #111827; border: 1px solid #1f2937; border-radius: 12px; padding: 1.75rem; }}
    h1 {{ margin: 0 0 0.5rem; font-size: 1.4rem; }}
    p {{ color: #9ca3af; line-height: 1.5; }}
    .badge {{ display: inline-block; padding: 0.2rem 0.6rem; border-radius: 9999px; font-size: 0.8rem; background: #064e3b; color: #6ee7b7; }}
    .links {{ display: flex; flex-wrap: wrap; gap: 0.75rem; margin-top: 1.25rem; }}
    a {{ display: inline-block; padding: 0.55rem 1rem; border-radius: 8px; text-decoration: none; font-weight: 500; font-size: 0.9rem; }}
    .primary {{ background: #2563eb; color: #ffffff; }}
    .secondary {{ background: #1f2937; color: #e5e7eb; border: 1px solid #374151; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>Nexora Coordinator <span class="badge">{status} · v{version}</span></h1>
    <p>Control plane API for the Nexora distributed compute fabric. Use the Operations Console to manage nodes, send connect invites, submit tasks, and inspect placement decisions.</p>
    <div class="links">
      <a class="primary" href="{dashboard_url}">Open Operations Console (:3000)</a>
      <a class="secondary" href="{join_url}">Join this Cluster (/join)</a>
      <a class="secondary" href="/docs">API Docs (/docs)</a>
      <a class="secondary" href="/health">Health (/health)</a>
    </div>
  </div>
</body>
</html>"""
        return HTMLResponse(content=body, status_code=200)
    return JSONResponse(
        {
            "service": "nexora-coordinator",
            "hostname": socket.gethostname(),
            "status": report.status,
            "version": report.version,
            "docs": "/docs",
            "health": "/health",
        }
    )


@router.get(
    "/health",
    summary="Health of the coordinator",
    description="`ready` (default) checks PostgreSQL and Redis; `live` only confirms the process responds. "
    "PostgreSQL failure returns 503, Redis failure reports `degraded` with 200.",
    response_model=HealthResponse,
    response_model_exclude_none=True,
    responses={503: {"model": HealthResponse, "description": "PostgreSQL unavailable"}},
)
async def health(
    response: Response,
    container: ContainerDep,
    probe: Annotated[Literal["ready", "live"], Query()] = "ready",
) -> HealthResponse:
    report = await container.health.report(probe)
    if report.status == "unavailable":
        response.status_code = 503
    return HealthResponse.from_report(report)
