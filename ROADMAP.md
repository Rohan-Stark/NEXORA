# Roadmap

Nexora v1 (the MVP) is feature complete: registration, heartbeats, scheduling with explanations, Docker
execution, log streaming, results, failover and an operations console. This page is where it goes next. Items are
ordered by value, not dated; the original product plan is in [docs/product/roadmap.md](docs/product/roadmap.md).

## v1.x: hardening and polish

- [ ] Run the Docker end-to-end suite on a Linux CI runner (the code path is written, not yet exercised on a daemon).
- [ ] Refuse the development-only local engine when `environment=production`.
- [ ] Owner-only ACL for the agent's state file on Windows.
- [ ] Firefox and WebKit browser projects for the dashboard; visual regression tests.
- [ ] `pip-audit` and container image scanning in CI.

## v2: a platform others can run

| Theme | What | Why |
|-------|------|-----|
| Authentication | Per-node join tokens with expiry, token rotation and revocation, operator login with roles | Today one static token guards everything |
| High availability | Several coordinators behind a load balancer; shared scheduler status; PostgreSQL failover | Today the coordinator is a single process |
| Scale | Heartbeat fast path in Redis, batched placement commits, read replicas for the console | The benchmarks show the per-heartbeat and per-placement transactions are the limits |
| Observability | Metrics endpoint (Prometheus), OpenTelemetry traces, long-term utilisation storage | Metrics history is as long as heartbeat retention |
| Scheduling | Node labels and tags, affinity and anti-affinity, priority aging, preemption, gang scheduling | Priority is strict, tags are unenforced |
| Data | Artefact store for task inputs and outputs; per-task registry credentials | Tasks cannot yet pass large data |
| Distribution | Signed installers for Windows, macOS and Linux agents; auto-update | Agents are installed by hand today |
| Dashboard | Server-sent events instead of polling; saved views; node drain and task cancellation | Polling adds up to one interval of delay |

## Later

Multi-tenancy and quotas, a marketplace of reusable task templates, AI-assisted scheduling, Kubernetes and cloud
burst targets. These are documented as ideas in `future/` and are deliberately out of scope until the platform
is multi-user.

Want to help? Pick an item, open an issue to agree the design, and follow [CONTRIBUTING.md](CONTRIBUTING.md).
