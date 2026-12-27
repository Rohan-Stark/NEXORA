# Security review

Scope: the Nexora coordinator, agent, Docker execution plane and dashboard as of Phase 7. Method: reading the code
paths that handle secrets, input, process execution and network exposure; running the dashboard's
proxy tests (`dashboard/tests/unit/proxy.test.ts`, see `dashboard/README.md`) and the end-to-end suite; checking dependencies with `npm audit`. This is a
review by the project's author, not an independent penetration test: treat it as a checklist and a risk register,
not as a certification.

Threat model in one paragraph: Nexora runs inside a **trusted private network** (a Tailscale tailnet or a LAN).
Nodes are machines the operator owns; the operator is a single trusted party. The attacker we design against is a
*compromised or curious task* (arbitrary code in a container), a *stray process on the network* that can reach the
coordinator, and *mistakes* (leaked logs, wrong environment). We do **not** defend against a hostile operator,
a compromised node's owner, or the open internet: there is no user authentication, no multi-tenancy and no TLS in
the application (see Risks).

## Summary

| Area | Verdict | Notes |
|------|---------|-------|
| Secrets handling | Good, with gaps | Tokens hashed at rest, constant-time comparison, never logged; static shared join and operator tokens, no rotation or revocation |
| Environment variables | Good | Settings validated at start-up (prefixes, minimum length); `.env` is git-ignored; the dashboard token stays on the server |
| Container isolation | Strong by default | No network, read-only root, non-root user, all capabilities dropped, no-new-privileges, resource limits, image allow-list, no Docker socket in tasks |
| Input validation | Strong | Typed, bounded, `extra=forbid` request models; body size cap; image reference grammar; env-name rules; control characters rejected |
| API validation | Strong | Every endpoint authenticated except `/health`; scope-checked; attempt-fenced agent reports; idempotency keys |
| Command injection | Strong for Docker, weak for the local engine | The Docker engine never touches a host shell; the development-only local engine runs a single-string command through the shell (by design, documented) |
| Log sanitisation | Partial | Structured-log fields are redacted by key; task output is stored as written and may contain a secret the task printed |
| Transport | Gap by design | Plain HTTP; rely on the private network or terminate TLS in front |
| Abuse resistance | Gap | No rate limiting, no per-operator audit identity |

## Findings and mitigations

Severity is for the intended deployment (private network, single operator).

### S-01 Dashboard accepted cross-site form posts (Medium, fixed in this phase)

The dashboard has no login, so any page the operator visits could make the browser send
`POST /api/coordinator/tasks` to it with a "simple" cross-site request (for example `text/plain`) that needs no CORS
preflight, and the proxy added the operator token. **Fix:** the proxy now requires `Content-Type: application/json`
on `POST` (which forces a preflight the dashboard never answers) and refuses requests whose `Origin` or
`Sec-Fetch-Site` shows a different site. Tested in `dashboard/tests/unit/proxy.test.ts` and `dashboard/e2e`.

### S-02 Static, shared join and operator tokens (Medium, accepted)

All agents register with one join token; the operator token is one value. A leaked join token lets anyone on the
network register a node (and receive work); a leaked operator token is full control. Tokens are generated, at least
32 characters, prefixed (`dmj_`, `dmo_`, `dmn_`) so scanners recognise them, hashed with SHA-256 at rest (node
tokens), compared in constant time and masked in logs. **Mitigation today:** keep them in the environment or a
secret store, restrict the network. **Recommendation:** per-node join tokens with expiry, an operator-token
rotation command, node-token revocation, then per-user credentials (v2).

### S-03 No TLS in the application (Medium, accepted by design)

Tokens and task data travel in clear text over HTTP. The reference deployment is a Tailscale/WireGuard network, which
encrypts and authenticates the transport. Do not expose the coordinator or the dashboard to an untrusted network.
**Recommendation:** document a reverse-proxy recipe (Caddy/nginx) and let the agent pin a CA.

### S-04 Task output may contain secrets (Medium, accepted)

Task stdout and stderr are stored and shown verbatim; the platform cannot know which text is a secret. Structured
platform logs are redacted by key name (`token`, `secret`, `password`, `credential`, `api_key`, ...). Environment
variables whose names look secret are removed from the *host* environment passed to local tasks. **Recommendation:**
retention limits already exist (`retention_logs_days`); add optional pattern-based scrubbing and a per-task
"do not store logs" flag.

### S-05 The local execution engine runs commands on the host (High if misused, mitigated by default)

`NEXORA_AGENT_EXECUTION_ENGINE=local` runs the task command as a host process with the agent's privileges, and a
single-string command goes through the system shell. It exists for development and tests. **Mitigation:** the
default engine is `docker`; the local engine is opt-in per agent. **Recommendation:** refuse to start the local
engine when `environment=production`.

### S-06 Docker daemon access is root-equivalent (High, inherent)

The agent talks to the Docker daemon, so whoever controls the agent controls the node (R-14). Tasks never see the
socket, host mounts or the host network. **Mitigation:** run the agent under a dedicated account, allow-list
images (`allowed_images`), keep Docker up to date, use rootless Docker or a sandboxed runtime (gVisor, Kata) for
untrusted workloads.

### S-07 No rate limiting or audit identity (Low to Medium, accepted)

Any holder of the operator token can submit unbounded tasks, and actions are not attributed to a person. The body
size cap (1 MiB), idempotency keys, bounded page sizes and bounded log ingestion limit accidental damage.
**Recommendation:** rate limits at the reverse proxy; operator identity and an audit trail with login (v2).

### S-08 Dependency exposure (Low)

`npm audit --omit=dev` for the dashboard and the pinned Python ranges are reviewed at release time; see
"Dependency check" below for the result at this commit.

### S-09 Agent state file permissions on Windows (Low, accepted)

The agent's `state.json` (node identity and the queue of undelivered results, which can include task output tails) is protected by POSIX mode 0600 only where the OS supports it. On Windows the
file sits under the user's profile (`%LOCALAPPDATA%`), which other standard users cannot read by default, but no
explicit ACL is applied. **Recommendation:** apply an owner-only ACL with `icacls` or the Win32 security API.

## Detailed review

### Secrets handling

- Coordinator settings require `auth_join_token` and `auth_operator_token` (>= 32 characters, fixed prefixes) and a
  `secret_key` (>= 32 characters) used only to sign pagination cursors. They are `SecretStr`, so `repr` and logs show
  `**********`.
- Node tokens are issued once at registration, stored as a SHA-256 hash and compared with `hmac.compare_digest`.
  Re-registration of the same machine rotates the token.
- The agent does not write its node token to disk (DM-0028): it registers at every start and holds the token in memory.
  Its `state.json` holds the node identity and the queue of undelivered results, and is created with owner-only
  permissions on POSIX (`restrict_to_owner` sets mode 0600). On Windows no explicit ACL is set: the file inherits the
  permissions of the user-profile directory it lives in (S-09).
- `.env` is git-ignored; `.env.example` holds placeholders only. CI uses throwaway values.
- Both structured-log pipelines (`coordinator/core/logger.py`, `agent/logging/logger.py`) replace the value of any
  key matching the sensitive pattern, recursively, before rendering.

### Environment variables

- Unknown or malformed values fail start-up with a validation error instead of running with defaults.
- Task environments reject names starting with `NEXORA_` (reserved), invalid identifiers and values over 4096
  characters; at most 64 variables.
- Local tasks inherit the host environment minus variables whose names look like secrets (`build_environment`);
  container tasks receive only what the task declares.
- The dashboard reads `NEXORA_OPERATOR_TOKEN` on the server; only `NEXT_PUBLIC_*` values reach the browser, and the
  only one is the polling interval.

### Container isolation

Defaults of the Docker engine (DM-0040, DM-0041, DM-0044): network `none`; read-only root filesystem with a size-limited
tmpfs for scratch; user `65534:65534`; `cap_drop: ALL`; `no-new-privileges`; PID limit; memory, CPU and disk limits
from the task and the node's caps; host, `container:` and privileged networking refused by the builder; image
references must match a strict grammar **and** an allow-list (`python`, `node`, `ubuntu` by default); containers are
labelled, removed after every run, and orphans are swept. Untested here: behaviour on a real daemon (KI-11).

### Input validation

- Pydantic v2 request models with `extra=forbid`, numeric bounds (`cpu_cores` 0 to 4096 with two decimals,
  `memory_mib` 16 to 16 TiB, `timeout_seconds` 1 to 86400, `priority` 0 to 100, `max_attempts` 1 to 5), length limits and
  control-character rejection for names.
- Image references: regex for registry/name/tag/digest. Command items 1 to 4096 bytes, at most 64.
- Body size limited by middleware (`http_max_body_bytes`, 1 MiB by default).
- Pagination cursors are HMAC-signed and bind sort key and id; a tampered cursor is a 422.
- SQL is composed only through SQLAlchemy expressions with bound parameters; the benchmarks and tests that build SQL
  strings are not part of the shipped code.

### API validation

- Operator endpoints require the operator token; agent endpoints require the caller's own node token and check that
  the node id in the body is the caller. Reports carry an *attempt* number, so a late report from a superseded
  attempt is rejected (`STALE_ATTEMPT`).
- Task submission supports `Idempotency-Key` (same key and same body returns the original, different body is 409).
- Error responses use one envelope, never include stack traces, and carry a correlation id.
- The OpenAPI document and docs are disabled when `app_env=production`.

### Command injection

- Docker engine: the command is an argument list passed to the container runtime; the host never builds a shell line.
- Local engine: a list runs without a shell (`python`/script extensions select an interpreter); only a one-element
  string containing whitespace is run through the shell, which is the documented dev behaviour (S-05).
- The dashboard builds upstream URLs from path segments that are individually percent-encoded; `.`/`..`/empty
  segments are refused.

### Log sanitisation

Platform logs: key-based redaction (above), JSON rendering (newlines in values are escaped, so log-forging by
embedding a newline is not possible). Task logs: stored raw, but rendered by React as text (no HTML injection),
size-capped per line (8 KiB), per task (entries and bytes) and per batch.

## Risk register

| ID | Risk | Likelihood | Impact | Status |
|----|------|-----------|--------|--------|
| S-01 | Cross-site request abuses the unauthenticated dashboard | Medium | High | Fixed (content-type and origin checks) |
| S-02 | Leaked static token | Medium | High | Accepted; rotate manually; v2 per-node and per-user credentials |
| S-03 | Traffic readable on an untrusted network | Low (private network) | High | Accepted; use Tailscale/TLS proxy |
| S-04 | Secret printed by a task is stored | Medium | Medium | Accepted; retention and scrubbing recommended |
| S-05 | Local engine used in production | Low | High | Mitigated by default; refuse in production (recommended) |
| S-06 | Docker daemon compromise | Low | High | Inherent; hardening guidance in the runbook |
| S-07 | No rate limit or audit identity | Medium | Medium | Accepted; v2 |

## Recommendations (ordered)

1. Make the agent refuse the local engine when `environment=production`.
2. Add token rotation and node revocation (v2 auth work), then operator login in front of the dashboard.
3. Publish a TLS reverse-proxy recipe and document the tailnet assumption in the installation guide.
4. Add optional output scrubbing and a "no log retention" task flag.
5. Run the Docker end-to-end suite on a Linux CI runner and add `pip-audit` and container image scanning to CI.

## Dependency check

Recorded at the end of Phase 7 (see the final report for the command output): `npm audit --omit=dev` in `dashboard/`.
