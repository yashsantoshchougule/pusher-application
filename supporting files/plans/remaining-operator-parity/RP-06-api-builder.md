# RP-06 — API Builder

## Implementation prompt

Keep the completed editor and dry-run UI. The website additionally shows per-step aggregates in live load-test telemetry and the saved report. Use the existing compact step delta in `worker_process.py`, adding the last actual HTTP status and sample time. In `load_engine.py`, merge counts and latency within the same run and keep the newest HTTP observation even when worker batches arrive out of order. Timeouts have no HTTP status and must not erase a measured one. Publish the same bounded step table from live snapshots and persisted reports, excluding request values and URL query strings.

Add a shared accessible table for Dashboard and Reports. Include method/path, request/pass/fail counts, average latency, and last HTTP status. Preserve older rows that lack status. Verify ordered and out-of-order worker delta folding with synthetic results and run report, engine, frontend and loopback checks. Existing JSON storage can accept additive fields. No schema migration is needed.
