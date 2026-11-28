# Naming conventions

## Product and packages

| Thing | Convention | Example |
|-------|------------|---------|
| Product | Nexora in prose, `nexora` in identifiers | |
| Python import packages | `nexora_<component>` at `<component>/src/nexora_<component>/` | `nexora_coordinator` |
| Python modules, functions, variables | `snake_case` | `place_task` |
| Python classes, exceptions | `PascalCase`; exceptions end in `Error` | `PlacementError` |
| Constants, enum members (enum classes are `PascalCase`) | `UPPER_SNAKE_CASE` | `MAX_RETRIES`, `NodeState.READY` |
| Test files and functions | `test_<module>.py`, `test_<unit>_<condition>_<expected>` | `test_filter_node_without_docker_is_rejected` |
| TypeScript files | `kebab-case.ts(x)`; components `PascalCase` exports | `node-table.tsx` exports `NodeTable` |
| TypeScript variables, functions | `camelCase`; types `PascalCase` | |

## Configuration and infrastructure

| Thing | Convention | Example |
|-------|------------|---------|
| Environment variables | `NEXORA_<AREA>_<NAME>` | `NEXORA_POSTGRES_PASSWORD` |
| Compose services | lowercase singular | `postgres`, `redis` |
| Containers, volumes, networks | `nexora-<name>` | `nexora-postgres-data` |
| Container labels on task containers | `nexora.<key>` | `nexora.task` |
| Docker images | `nexora/<component>:<version>` | `nexora/coordinator:0.1.0` |

## Data and API (rules; concrete names come in Phase 1)

| Thing | Convention |
|-------|------------|
| Database tables | plural `snake_case` |
| Columns | `snake_case`; timestamps end `_at`; durations carry unit |
| Constraints and indexes | `pk_<table>`, `fk_<table>_<col>`, `uq_<table>_<cols>`, `ix_<table>_<cols>` |
| JSON fields | `snake_case` |
| Enumeration values | lowercase `snake_case` strings |
| Domain terms | node, agent, task, placement, execution; used consistently, defined in a glossary in Phase 1 |

## Observability

| Thing | Convention | Example |
|-------|------------|---------|
| Log event names | `<domain>.<action>` lowercase, past tense or state | `node.registered` |
| Metric names | `nexora_<component>_<name>_<unit>` | `nexora_coordinator_placement_duration_seconds` |

## Documents

| Thing | Convention |
|-------|------------|
| Decision IDs | `DM-NNNN`, zero-padded, never reused |
| Doc files | `kebab-case.md` |
| Memory files | `kebab-case.md`; skills `<domain>_skill.md` |
