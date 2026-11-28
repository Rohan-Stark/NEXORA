# Log streaming

How a container's output reaches the coordinator while the task runs, and what happens when it cannot.
Code: `agent/execution/log_capture.py`, `agent/logging/streamer.py`. Decision: DM-0042.

## Pipeline

```mermaid
flowchart LR
    C[Container stdout / stderr] -->|follow, timestamped frames| LC[LogCapture]
    LC -->|complete lines, non-blocking| S[TaskLogSink]
    EV[Execution events] -->|system stream| S
    S --> LS[LogStreamer: per-task ordered channel]
    LS -->|batches| API[POST /tasks/id/logs]
    LS -. failed batches .-> ST[(local state file)]
    ST -. restored at start .-> LS
```

| Stage | Responsibility |
|-------|----------------|
| `LogCapture` | follows stdout and stderr of one container from its first byte, joins frames into lines, cuts lines over 8192 characters, keeps a bounded tail per stream, counts bytes and lines |
| `TaskLogSink` | gives every line a level (stdout `info`, stderr `warning`, platform events `info`/`warning`/`error`) and a stream (`stdout`, `stderr`, `system`) |
| `LogStreamer` | assigns a gapless `seq` per attempt, batches within the coordinator's advertised limits, delivers with backoff, keeps what it cannot deliver |
| Coordinator | stores entries idempotently by (`attempt`, `seq`), enforces per-task caps, serves them in order |

Capture is real time: output is forwarded as it is produced and the streamer flushes every `LOG_FLUSH_INTERVAL`
(default 1 s), so the expected delay from `print` to the coordinator is about one flush interval plus network
time. Platform events (image pull, container start, limit warnings, cleanup) travel on the same channel.

## Collection modes

| Mode | Where |
|------|-------|
| Real-time streaming | the follow streams, delivered every flush interval |
| Buffered collection | per-task channel buffer and retry queue in the streamer; the capture's own tail (default 64 KiB per stream) |
| Final archive | `<state>/executions/<task>-<attempt>.json` with the result, tails and events |

## Not losing lines

| Failure | What happens |
|---------|--------------|
| The stream to the Docker daemon breaks | `LogCapture` reopens it `since` the last timestamp, skipping frames already forwarded (including several frames at one instant), up to five times |
| It cannot be reopened | the stream is flagged incomplete; after the container exits the agent reads the runtime's stored logs from the last position (`get_logs`) and forwards what was missing; if that fails too, an error event says output is missing |
| The container ends | the supervisor waits up to `LOG_DRAIN_TIMEOUT` for both streams to reach their end before the container is removed, so the last lines are read before cleanup |
| The coordinator is down or slow | batches stay in the per-task retry queue and are resent with backoff; the queue is written to the local state file after a failure and at shutdown, and restored at the next start |
| A batch is too large (413) | it is split in halves and resent |
| The coordinator refuses a batch (4xx) | dropped and counted (`logs_dropped_count`); the cause is a bug or a cap, not an outage |
| The same batch is sent twice | harmless: the coordinator ignores duplicates of (`attempt`, `seq`) |

Metrics: `log_delivery_failures` counts every failed delivery, `logs_sent_count` and `logs_dropped_count`
count entries. The health endpoint lists `pending.log_entries`.

## Limits that remain

* **Bounded memory**: more than `LOG_MAX_PENDING_ENTRIES` (default 50 000) undelivered entries drops the oldest
  and logs an error. That is a deliberate trade against exhausting the agent's memory during a long outage.
* **Coordinator caps**: 20 000 entries and 10 MiB per task by default; beyond that the coordinator drops entries
  and writes one truncation marker (`log_truncated` on the task).
* **Crash window**: entries still in the in-memory buffer when the agent process is killed are lost; the
  streamer persists failed batches each round, so the exposure is about one flush interval of fresh output.
* **Two streams, one clock**: stdout and stderr are separate streams in Docker; their relative order is the
  runtime's timestamps, not a guarantee.
* **Docker's own log rotation**: the json-file driver is capped (10 MiB, two files). A consumer that falls more
  than that behind could lose output; the capture reads continuously, so this needs a long agent stall.
