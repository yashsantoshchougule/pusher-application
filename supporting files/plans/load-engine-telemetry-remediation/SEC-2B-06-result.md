# SEC-2B-06 - Backend `traffic_schedule` & Worker Stagger Divergence

## Issue
- **ID:** `SEC-2B-06` (`Should Fix`, #6 in [Master Report](./00-master-report.md))
- **Symptom:**
  - `host_ram_snapshot()["traffic_schedule"]` (`backend/core/system_limits.py`) omitted schedule constants for `spike_test`, `stress_ladder`, and `soak_run`, leaving duplicated literals across `worker_process.py` and `frontend/src/lib/consoleState.js`.
  - `_ProcessWorkerRunner._ensure_workers` (`backend/core/worker_process.py`) lacked `_vu_wake_event` zero-poll gating on downward/upward transitions and omitted Spec 03 startup micro-staggering (`64`/`250` slots).
  - Also caught during full-suite verification: `backend/api/auth_deps.py` lacked unified MFA/email/deletion enforcement on `verify_active_auth_token` and `get_verified_user` dependency on `get_admin_user`, and `load_engine.py` / `test_part4` benefited from placing post-save DLQ recovery after `broadcast_ws_telemetry` and awaiting `wait_until_done()` when checking WS completion frames.
- **Impact:** Traffic profile constants risked UI/engine drift, scale-down cancelled active VU tasks abruptly while scale-up lacked SYN-burst micro-staggering, and `/api/auth/admin-only` / `/verify-token` missed verified/MFA parity.

## How it occurred
- Secondary schedule profiles (`spike_test`, `stress_ladder`, `soak_run`) were added directly in `calculate_active_vus` and `trafficSchedule()` without promoting their ratios into `system_limits.py`.
- `_ProcessWorkerRunner` replaced dormant event gating with plain task list slicing/cancellation.

## How it was solved
- **Plan:** [`SEC-2B-06-traffic-schedule-and-worker-stagger.md`](./SEC-2B-06-traffic-schedule-and-worker-stagger.md)
- **Single-Source Traffic Schedule (`backend/core/system_limits.py`, `backend/core/worker_process.py`, `frontend/src/lib/consoleState.js`):** Added `SPIKE_BASE_RATIO`, `SPIKE_START_PROGRESS`, `SPIKE_END_PROGRESS`, `STRESS_START_RATIO`, and `SOAK_RATIO`, exported them under `host_ram_snapshot()["traffic_schedule"]`, and wired both `calculate_active_vus` and `trafficSchedule` to read them cleanly.
- **Event Gating & Micro-Staggering (`backend/core/worker_process.py`):** Added `_vu_wake_event`, `_wake_workers()`, `_active_vu_limit` gating in `_vu_worker` and `_vu_journey_worker`, `_flush_delta` active-VU count alignment, and shared `_stagger_delay` / `_micro_stagger` (`64` slots for `64 <= target < 500`, `250` slots for `>= 500`, `4ms` step).
- **Auth Dependency & Finish-Broadcast Race Fixes (`backend/api/auth_deps.py`, `backend/core/load_engine.py`):** Unified `verify_active_auth_token(..., allow_pending_deletion=False)` across `get_current_user` and `resolve_operator`, switched `get_admin_user` to `Depends(get_verified_user)`, and placed best-effort `replay_pending_dlq(limit=10)` after `broadcast_ws_telemetry(..., include_timeline=True)`.

## Testing
- `.venv\Scripts\python.exe -m pytest "supporting files/testing/unit" -q` → **exit `0`**: `82 passed, 1 warning in 32.82s`.
- `node --test "supporting files/testing/unit/test_console.mjs"` → **exit `0`**: `17 passed, 0 failed`.
- `npm --prefix frontend run build` → **exit `0`**: `1542 modules transformed`, built in `7.49s`.
- `node "supporting files/testing/verification/check_bundle_size.mjs"` → **exit `0`**: `Verified 21 JavaScript chunks. Largest: 230.49 kB. All palette values present.`

## Result
- **Status:** `Resolved` across full backend `pytest`, frontend `node --test`, production Vite build, bundle/palette audit, and doc integrity checks.
