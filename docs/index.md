# Nexora

Nexora aggregates Windows, Linux and macOS devices into one compute fabric. Nodes register and report
their resources, a coordinator schedules tasks onto them and explains each placement, agents run those tasks in
hardened Docker containers and stream logs and results back, and a dashboard shows cluster state, logs and monitoring.

!!! info "Status"
    The v1 scope (coordinator, agent, scheduler with failover, execution plane, operations console) is complete and
    validated end to end. Read the [final report](final-report.md) for exactly what was verified and what was not, and the
    [architecture review](architecture-review.md) for strengths, weaknesses and next steps.

## Where to start

| If you want to | Read |
|----------------|------|
| Understand the system | [Architecture overview](architecture/overview.md), then [system design](architecture/system-design.md) |
| Run a cluster in ten minutes | [Deployment](architecture/deployment.md) and the repository README |
| Give or watch a demonstration | [Five-minute demo script](demo/demo-script.md) |
| Prepare to talk about the project | [Interview package](interview/project-summary.md) |
| Operate it when something breaks | Runbooks: [node](runbooks/node-recovery.md), [coordinator](runbooks/coordinator-recovery.md), [Redis](runbooks/redis-recovery.md), [Docker](runbooks/docker-recovery.md) |
| Judge its performance | [Benchmark reports](testing/benchmark-reports.md) |
| Judge its security | [Security review](security-review.md) |
| See why things are the way they are | [Decisions ledger](decisions/index.md) |
| Contribute | [Development workflow](engineering/development-workflow.md) |
| Set up a machine | [Installation](infrastructure/installation.md) |
| Know what comes next | [MVP scope](product/mvp-scope.md) and [roadmap](product/roadmap.md) |
