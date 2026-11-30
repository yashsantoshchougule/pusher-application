# SEC-2B-02 - Post-Run Cache Drops Chart Timeline (`run_manager.py:67`)

## Issue
- **ID:** `SEC-2B-02` (`Must Fix`, #2 in [Master Report](./00-master-report.md))
- **Symptom:** `RunManager.release_owner` (`backend/core/run_manager.py:67`) stored `engine.snapshot()` (which defaults to `include_timeline=False`) into the `120s` post-run `_recent` cache, dropping `"timeline_points"` on post-run HTTP `/api/load/status?include_timeline=true` recovery polls and `/api/load/ws` reconnect snapshots.
- **Impact:** Operators reloading or reconnecting immediately after a run finished received `COMPLETED` telemetry without chart points, clearing `ProjectHealthChart` until opening the archived report.

## How it occurred
- `LoadEngine.snapshot()` excludes `timeline_points` unless `include_timeline=True` is supplied. While `_finish_run()` broadcast `include_timeline=True` over live WebSocket, `RunManager.release_owner` called `engine.snapshot()` with the default `False` and `load_router.get_load_status` returned `run_manager.recent_telemetry(actor.user_id)` verbatim.

## How it was solved
- **Plan:** [`SEC-2B-02-post-run-cache-timeline.md`](./SEC-2B-02-post-run-cache-timeline.md)
- **Cached Timeline (`backend/core/run_manager.py`):** Updated `RunManager.release_owner` to store `engine.snapshot(include_timeline=True)` and extended `RunManager.recent_telemetry(owner_id, *, include_timeline: bool = True)` so `include_timeline=True` returns the full cached snapshot while `include_timeline=False` filters out `"timeline_points"` non-destructively.
- **Router Forwarding (`backend/api/load_router.py`):** Passed `include_timeline=include_timeline` to `run_manager.recent_telemetry(...)` in `get_load_status` while keeping WebSocket reconnect snapshots (`include_timeline=True`) complete.
- **Verification Test (`supporting files/testing/unit/test_part4_load_engine_and_breakers.py`):** Added `test_post_run_recent_telemetry_cache_preserves_timeline_for_recovery` verifying post-run cache entries across `recent_telemetry`, `/api/load/status?include_timeline=true`, `/api/load/status`, and `/api/load/ws`.

## Testing
- `.venv\Scripts\python.exe -m pytest "supporting files/testing/unit/test_part4_load_engine_and_breakers.py" -q` → **exit `0`**: `26 passed, 1 warning in 19.86s`.

## Result
- **Status:** `Resolved` across unit tests, REST recovery polling, and WebSocket reconnect snapshots.
