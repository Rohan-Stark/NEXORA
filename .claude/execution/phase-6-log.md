# Phase 6 log

2026-11-28: built the operations console (DM-0045 to DM-0049).

Backend first, because the console must show real data: task `priority` (migration `0004`), the cluster summary
and scheduler status endpoints, task names in placement history. Then the dashboard: proxy and service layer,
hooks, design system, nine pages, tests, docs and CI.

Findings from running against the real coordinator:

- Stale-node detection built on the PostgreSQL `last_seen_at` flagged healthy nodes, because that column is only
  refreshed every `liveness_persist_interval_seconds`; it now uses the live heartbeat time (DM-0046), and node
  responses report the later of the two.
- A node's GPU is exclusive, so a second GPU task waits until the first finishes; the e2e seed submits them in
  sequence.
- axe found three real problems: badge contrast, focusable chart internals inside an `aria-hidden` frame, and
  nested image roles in the pie chart.
- The task `name` filter is exact, not "contains"; the label was corrected rather than the API changed.
- The readiness check that hard-coded revision `0002` (Phase 5 finding) is now guarded by a test against the
  Alembic head, and moved to `0004`.
- A fresh database migrates `0001` to `0004` cleanly (the e2e coordinator creates one per run).

Not verified: browsers other than Chromium; a real Docker daemon (still no Docker on this PC); timings on a normal
workstation (this machine has 4 GiB of RAM at about 95 % use, so page timings varied from 150 ms to over 2 s).
