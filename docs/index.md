# Nexora

Nexora aggregates Windows, Linux and macOS devices into one compute fabric. Nodes register and report
their resources, a coordinator schedules tasks onto them, agents run those tasks in Docker containers,
and a dashboard shows cluster state, logs and monitoring.

!!! info "Current phase"
    Phase 2 provides the coordinator. Start with [coordinator operations](api/coordinator.md) for the
    offline checks or a provisioned deployment. The agent, scheduler loop and dashboard are not implemented.

## Where to start

| If you want to | Read |
|----------------|------|
| Understand the system | [Architecture overview](architecture/overview.md) |
| See why things are the way they are | [Decisions ledger](decisions/index.md) |
| Contribute | [Development workflow](engineering/development-workflow.md) |
| Set up a machine | [Installation](infrastructure/installation.md) |
| Know what will be built | [MVP scope](product/mvp-scope.md) and [roadmap](product/roadmap.md) |
