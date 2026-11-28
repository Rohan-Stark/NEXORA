# Reference study

!!! warning "Evidence level"
    These notes are drawn from the projects' public architecture documentation. The repositories have not
    yet been cloned or code-read (see known issue KI-03). Run `infra/scripts/clone-references.ps1` (or
    `.sh`), verify the claims below against source, and record corrections here. No code is copied from
    any of these projects; only patterns are extracted.

## Patterns adopted or considered

| Project | Pattern | Use in Nexora |
|---------|---------|----------------|
| Kubernetes | Two-phase scheduling (filter then score); node agent (kubelet) reports status; node heartbeats via lightweight leases separate from heavy status; declarative desired vs observed state with reconciliation loops | Scheduler skill; cheap liveness separate from state records; agent reconcile layer |
| Hashicorp Nomad | Clients initiate contact with servers; bin-packing vs spread placement; evaluations that record why placement failed; TTL-based client heartbeats with grace | DM-0010; explainable scheduling; liveness grace period |
| Ray | Per-node daemon with a resources model (logical resource requests); central control store | Resource requests as reserved amounts; measured node capacity |
| Temporal | Workers pull work from task queues; durable history as the source of truth; retries and timeouts as first-class | Agent pull/outbound model; PostgreSQL as durable record; explicit timeout and retry policy per task |
| Apache Airflow | Metadata database as central state; scheduler separate from executor; task state machine | Authoritative DB; explicit task state machine; scheduler and executor separation |
| Coolify | Self-hosted control UI managing Docker on remote servers; resource-centric dashboard (servers, applications, logs) | Dashboard information architecture; Docker-first execution |
| OpenTelemetry Collector | Receiver, processor, exporter pipeline; backpressure and batching | Log ingestion pipeline stages; bounded buffers |

## Patterns deliberately not adopted now

| Pattern | Reason |
|---------|--------|
| Embedded consensus (Raft) | PostgreSQL already provides durability at the target scale; see scalability analysis |
| Full declarative API with controllers | Larger surface than the MVP needs; revisit with AI orchestration |
| Custom plugin system for schedulers | Premature; one scheduler with clear interfaces first |

## Verification checklist (after cloning)

- [ ] Kubernetes: scheduler framework stages; node lease mechanism.
- [ ] Nomad: client heartbeat TTL behavior; evaluation and plan flow.
- [ ] Ray: raylet resource accounting.
- [ ] Temporal: task queue polling semantics.
- [ ] Airflow: scheduler and executor boundary.
- [ ] Coolify: dashboard navigation structure.
- [ ] OpenTelemetry Collector: pipeline component contracts.
