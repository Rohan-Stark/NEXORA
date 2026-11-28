# Skill: infrastructure

**Owner:** DevOps Engineer. **Reviewer:** Platform Engineer.

## Responsibilities

Local infrastructure, containers, networking.

## Rules

1. `docker compose up -d` from a fresh clone plus `.env` must yield a healthy backing-service stack.
2. No default or committed secrets. Required variables use `${VAR:?message}` so Compose fails fast.
3. Published ports bind to `127.0.0.1` unless a decision record says otherwise.
4. Every service has a healthcheck; dependents use `depends_on` with `condition: service_healthy`.
5. Images are pinned to a major version at minimum; `latest` is forbidden.
6. Container, volume and network names are prefixed `nexora-`.
7. Dockerfiles (added when components exist): multi-stage, non-root user, no build tools in the final
   image, `.dockerignore` present.
8. Tailscale is a host-level prerequisite (DM-0008); Nexora never embeds or stores Tailscale auth keys.
9. CI validates docs build and Compose config on every pull request.

## Done when

A new contributor follows `docs/infrastructure/installation.md` verbatim and reaches a healthy stack with
no undocumented steps.
