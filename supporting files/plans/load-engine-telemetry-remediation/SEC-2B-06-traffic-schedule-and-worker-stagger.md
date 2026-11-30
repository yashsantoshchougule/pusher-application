# SEC-2B-06 — Backend `traffic_schedule` & Worker Stagger Divergence

**Priority:** Should Fix (#6 in [Master Report](./00-master-report.md))  
**Governing Rules & Specs:** [`safety_limits.md`](../../rules/safety_limits.md), [`03_load_engine_scaling_and_traffic_modes.md`](../../pusher%20features%20and%20details/03_load_engine_scaling_and_traffic_modes.md), [`00-master-report.md`](./00-master-report.md)

---

## 1. Problem, Visible Impact & Root Cause

1. **`host_ram_snapshot()["traffic_schedule"]` Omits Secondary Mode Constants (`backend/core/system_limits.py`, `backend/core/worker_process.py`, `frontend/src/lib/consoleState.js`):**
   - `system_limits.py` publishes `STEP_RAMP_*` and `RUSH_WARMUP_*` constants under `host_ram_snapshot()["traffic_schedule"]`, whereas `spike_test`, `stress_ladder`, and `soak_run` literals (`0.25`, `0.30`, `0.70`, `0.10`, `0.80`) remain duplicated inline across `worker_process.py:123-135` and `frontend/src/lib/consoleState.js:130-135`.
2. **Worker Task Management Omits `_vu_wake_event` Gating & Startup Micro-Staggering (`backend/core/worker_process.py`):**
   - `Spec 03` and `safety_limits.md` prescribe zero-poll `asyncio.Event` (`_vu_wake_event`) gating so dormant VUs consume zero CPU wakeups and survive downward schedule transitions without mid-request task cancellation, plus `64`–`250` slot startup micro-staggering (`0.004s` step) for runs with `>= 64` VUs to prevent instantaneous TCP SYN/handshake storms.
   - Currently `_ensure_workers` cancels tasks immediately on scale-down (`desired_count < current`) and launches tasks with zero initial stagger delay.

---

## 2. Expected Behavior & Acceptance Criteria

1. **Single-Source Schedule Constants (`backend/core/system_limits.py` -> `worker_process.py`, `consoleState.js`):**
   - Export `SPIKE_BASE_RATIO = 0.25`, `SPIKE_START_PROGRESS = 0.30`, `SPIKE_END_PROGRESS = 0.70`, `STRESS_START_RATIO = 0.10`, and `SOAK_RATIO = 0.80` in `system_limits.py` and include `spike_base_ratio`, `spike_start_progress`, `spike_end_progress`, `stress_start_ratio`, and `soak_ratio` inside `host_ram_snapshot()["traffic_schedule"]`.
   - Consume those constants in `worker_process.calculate_active_vus` and `consoleState.trafficSchedule` (with safe defaults when older partial fixtures omit them).
2. **`_vu_wake_event` Gating & Micro-Staggering (`backend/core/worker_process.py`):**
   - Initialize `self._vu_wake_event = asyncio.Event()`, `self._wake_workers()`, and `self._active_vu_limit` (defaulting to `self.worker_vu_cap` for direct unit helpers, reset to `0` at start of `run()`).
   - Gate `_vu_worker` and `_vu_journey_worker` iterations on `if vu_index >= self._active_vu_limit: await self._vu_wake_event.wait(); continue` and wake all dormant tasks via `_wake_workers()` whenever `_active_vu_limit` increases or `_trigger_trip` / shutdown runs.
   - Apply startup micro-staggering (`64` slots for `64 <= global_target_vus < 500`, `250` slots for `>= 500`, `4ms` step indexed by `(worker_id * 17 + vu_index) % slots`) via a shared `_micro_stagger` helper across both single-URL and journey workers.
3. **Tests:**
   - Assert `host_ram_snapshot()["traffic_schedule"]` exposes all `spike_*`, `stress_*`, and `soak_ratio` fields cleanly (`test_part2_control_plane_auth.py`), `trafficSchedule()` consumes them dynamically (`test_console.mjs`), and `_ProcessWorkerRunner` suspends/resumes VUs cleanly via `_vu_wake_event` and computes micro-stagger delays cleanly (`test_part4_load_engine_and_breakers.py`).

---

## 3. Detailed Implementation Prompt & Ordered Steps

1. Update [`backend/core/system_limits.py`](../../../backend/core/system_limits.py) to add and export `SPIKE_*`, `STRESS_START_RATIO`, and `SOAK_RATIO` under `traffic_schedule`.
2. Update [`frontend/src/lib/consoleState.js`](../../../frontend/src/lib/consoleState.js) `trafficSchedule()` to consume `schedule.{soak_ratio, stress_start_ratio, spike_base_ratio, spike_start_progress, spike_end_progress}`.
3. Update [`backend/core/worker_process.py`](../../../backend/core/worker_process.py):
   - Import the schedule constants for `calculate_active_vus`.
   - Add `_vu_wake_event`, `_wake_workers()`, `_active_vu_limit` gating in `_vu_worker`/`_vu_journey_worker`/`_ensure_workers`, `_flush_delta` active count alignment, and shared `_micro_stagger`.
4. Add unit tests across [`test_console.mjs`](../../testing/unit/test_console.mjs), [`test_part2_control_plane_auth.py`](../../testing/unit/test_part2_control_plane_auth.py), and [`test_part4_load_engine_and_breakers.py`](../../testing/unit/test_part4_load_engine_and_breakers.py).
5. Run the complete final verification suite (`verify_docs_integrity.py`, `pytest`, `node --test`, `npm --prefix frontend run build`, `check_bundle_size.mjs`), write `SEC-2B-06-result.md`, and finalize [`00-master-report.md`](./00-master-report.md).
