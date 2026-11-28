# Execution plane summary

Code: `agent/execution/`. Docs: `docs/architecture/execution-plane.md`, `container-runtime.md`,
`log-streaming.md`, `security-model.md`, `docs/api/execution.md`. Decisions DM-0038 to DM-0044.

- **Seam:** `DockerClient` (abstract) is the only way to reach a runtime; `SdkDockerClient` is the only module that
  imports `docker`. Tests use `FakeDockerClient` (tests/docker_fake.py, real subprocesses) and a mocked SDK.
- **Flow:** `RuntimeManager` -> `ExecutionManager` -> `DockerExecutionEngine`: validate image (allow-list) ->
  `ImageManager.ensure` -> `ContainerBuilder.build` (security policy) -> create/start via
  `ContainerLifecycleManager` -> `LogCapture` + `ExecutionMonitor` -> wait with timeout -> inspect -> drain logs
  -> `CleanupManager` -> `ExecutionResultCollector` (after cleanup, so the timeline is complete) -> result outbox.
- **States:** created, pulling_image, starting, running, exited | stopped | failed, cleaning, completed.
- **Failures:** categories image_pull, container_startup, execution, timeout, oom, node, communication with
  advice and a retry decision; the coordinator owns task retries.
- **Rules to keep:** never import `docker` outside `docker_client.py`; every execution ends in cleanup, even on
  cancellation; results are persisted in the outbox when queued; tests must not leave fake containers running
  (a running fake subprocess hangs loop teardown on Windows); harnesses that use the local engine set
  `execution_engine=local` and a coordinator with `scheduler_require_container_runtime=False`.
- **Unverified:** the real Docker daemon path (KI-11).
