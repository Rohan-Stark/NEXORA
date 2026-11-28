# Coordinator operations

The coordinator is the control plane, not a task runner. Submitting a task stores it as `queued`; the
scheduler loop (see [Scheduler API](scheduler.md)) places it on a node. There is no host command
execution or Docker socket in the coordinator.

## Verify without services

From the repository root, in a Python 3.12 virtual environment:

```console
python -m pip install -e ./coordinator -r infra/requirements/dev.txt
python -m pytest
python -m alembic -c coordinator/alembic.ini upgrade head --sql
python -m alembic -c coordinator/alembic.ini downgrade 0001:base --sql
```

None of these checks needs database credentials. The default pytest selection excludes integration and
E2E tests. The OpenAPI test builds the real factory without running its startup probes. `--sql` prints
PostgreSQL DDL; it neither connects nor changes a database. Offline checks do **not** establish that a
database accepted the migration or that the full coverage gate passed.

## Configure a deployment

Configuration comes from process environment or `.env` in the working directory. Use `.env.example`
as the inventory. For the six names below, the `NEXORA_` spelling wins over the plain spelling in
the same source; environment variables take precedence over `.env`.

| Setting | Meaning |
|---------|---------|
| `DATABASE_URL` | Required `postgresql+asyncpg://user:password@host:port/database` |
| `REDIS_URL` | Required `redis://` or `rediss://` address |
| `SECRET_KEY` | At least 32 characters of random secret material; rotating it invalidates existing page cursors |
| `APP_ENV` | `development`, `test`, or `production`; interactive docs are disabled in production |
| `LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL` |
| `API_VERSION` | OpenAPI version and `X-Nexora-API-Version` value; routes remain unprefixed |

Also set `NEXORA_AUTH_JOIN_TOKEN` (`dmj_` prefix) and `NEXORA_AUTH_OPERATOR_TOKEN` (`dmo_` prefix).
Generate a distinct random 32-byte value, URL-safe encoded, for each token and signing key. Do not put
them in source control or an agent's task environment. Use URL-safe database passwords with the Compose
template, or supply correctly percent-encoded DSNs when managing the dependencies separately.

## Start after provisioning

The following are **online** operations. Provision PostgreSQL 17 and Redis 7 first. Run migrations
as a deployment step using a role with DDL permissions; the web process does not apply migrations.
For host execution with environment or `.env` configured:

```console
python -m alembic -c coordinator/alembic.ini upgrade head
python -m nexora_coordinator
```

For Compose, with secrets supplied in `.env`, the alternative is:

```console
docker compose --profile coordinator build coordinator
docker compose --profile coordinator run --rm coordinator alembic upgrade head
docker compose --profile coordinator up -d coordinator
```

The default published address is `127.0.0.1:8000`. Keep bearer-token traffic on loopback or an
authorized encrypted transport. Use `/docs` or `/openapi.json` in development. `GET /health?probe=live`
does not touch dependencies. Readiness requires the supported PostgreSQL migration revision; a Redis
outage yields `200 degraded`, while a post-start database outage yields `503 unavailable`.
Do not run a downgrade on a populated deployment: the baseline downgrade drops the six tables.

## Surface and ownership

| Caller | Operations |
|--------|------------|
| Join credential | `POST /nodes/register`; re-registration preserves node identity and rotates its node token |
| Node credential | `POST /nodes/heartbeat`, `POST /tasks/{id}/started`, `POST /tasks/{id}/result`, `POST /tasks/{id}/logs` |
| Operator | `GET /nodes`, `GET /nodes/{id}`, `POST /tasks`, `GET /tasks`, `GET /tasks/{id}`, `GET /tasks/{id}/logs` |
| Public | `GET /health` |

See [API contracts](../architecture/api-contracts.md) for bodies, errors, pagination and retry semantics.
The factory assembles `NodeService`, `HeartbeatService`, `TaskService`, `LogService` and cluster read
models. A unit of work commits task changes, audit events and reservation changes together. Report an
incident with the `X-Correlation-Id` response header; the access log includes the same request ID,
HTTP status, path and processing time in milliseconds. There is no metrics server or public log tail.

## Full acceptance gate

The hosted `coordinator` CI job uses disposable PostgreSQL and Redis services. To run the same gate
elsewhere, explicitly set `NEXORA_TEST_DATABASE_URL` and `NEXORA_TEST_REDIS_URL` **for a test
environment only**. The test role needs `CREATEDB` and authority over its disposable databases.
Tests apply/roll back real migrations, exercise recovery and readiness, and remove their test data.

```console
python -m pytest -m "unit or integration" --cov=nexora_coordinator --cov-branch --cov-fail-under=85
```

The 85% repository gate exceeds Phase 2's 80% target. Neither a green unit run nor collecting the
integration tests substitutes for this command.