# SEC-2B-01 — Single-Process `browser_simulation` RAM Under-Estimation (`load_engine.py:442-446`)

**Priority:** Must Fix (#1 in [Master Report](./00-master-report.md))  
**Governing Rules & Specs:** [`memory_management.md`](../../rules/memory_management.md), [`03_load_engine_scaling_and_traffic_modes.md`](../../pusher%20features%20and%20details/03_load_engine_scaling_and_traffic_modes.md), [`00-master-report.md`](./00-master-report.md)

---

## 1. Problem, Visible Impact & Root Cause

1. **Single-Process Runs Under-Estimate RAM When `browser_simulation=True` (`backend/core/load_engine.py:442-446`):**
   - `system_limits.py` defines both `RAM_PER_VU_MB = 0.20` (Standard mode) and `BROWSER_RAM_PER_VU_MB = 0.35` (Browser-weight mode), and `RunManager.reserve_and_start` validates VU capacity against `calculate_max_allowed_vus(ram_limit_mb, browser_simulation=browser_mode)`.
   - `frontend/src/pages/workspace/DashboardView.jsx` estimates `Est. RAM` using `browser_ram_per_vu_mb` (`0.35`) when `traffic.browser_simulation` is enabled.
   - **Root Cause:** In `LoadEngine._consume_delta` (`backend/core/load_engine.py:445-446`), when `self.use_multiprocess` is `False` (any `< 128` VU or `< 290 MB` single-process run), `self.last_rss_mb` is computed unconditionally using `RAM_PER_VU_MB` (`0.20`) instead of switching to `BROWSER_RAM_PER_VU_MB` (`0.35`) when `self.browser_simulation` is `True`.
   - **Visible Impact:** Live telemetry (`ram_mb`), post-run persisted `test_runs.ram_mb`, and Report `Reported engine RAM` under-report RAM consumption by `0.15 MB/VU` (~`43%` low on the per-VU term) for single-process Browser-weight runs.

---

## 2. Expected Behavior & Acceptance Criteria

1. `backend/core/load_engine.py` imports `BROWSER_RAM_PER_VU_MB` alongside `BASE_ENGINE_RAM_MB` and `RAM_PER_VU_MB` from `backend.core.system_limits`.
2. In `LoadEngine._consume_delta`:
   - When `self.use_multiprocess` is `True`, keep summing worker process `rss_mb` (clamped at `>= float(BASE_ENGINE_RAM_MB)`).
   - When `self.use_multiprocess` is `False`, select `per_vu_mb = BROWSER_RAM_PER_VU_MB if self.browser_simulation else RAM_PER_VU_MB` and compute `round(BASE_ENGINE_RAM_MB + per_vu_mb * int(delta.get("active_vus") or 0), 2)`.
3. Regression tests prove:
   - Standard single-process `LoadEngine(browser_simulation=False)` computes `50 + 0.20 * active_vus`.
   - Browser-weight single-process `LoadEngine(browser_simulation=True)` computes `50 + 0.35 * active_vus` in both live `snapshot()["ram_mb"]` and persisted report payload.

---

## 3. Detailed Implementation Prompt & Ordered Steps

1. Update [`backend/core/load_engine.py`](../../../backend/core/load_engine.py):
   - Import `BROWSER_RAM_PER_VU_MB` from `backend.core.system_limits`.
   - Update the `else:` branch in `LoadEngine._consume_delta` (`#L445-446`) to use `BROWSER_RAM_PER_VU_MB` when `self.browser_simulation` is `True` and `RAM_PER_VU_MB` otherwise.
2. Add a targeted regression test in [`supporting files/testing/unit/test_part4_load_engine_and_breakers.py`](../../testing/unit/test_part4_load_engine_and_breakers.py) exercising `_consume_delta` on both `browser_simulation=False` and `browser_simulation=True` (`use_multiprocess=False`).
3. Run `verify_docs_integrity.py` and `pytest` (`test_part4_load_engine_and_breakers.py`), then save verification output in `SEC-2B-01-result.md` and update [`00-master-report.md`](./00-master-report.md).
