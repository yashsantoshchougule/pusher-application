# SEC-2B-01 - Single-Process `browser_simulation` RAM Under-Estimation (`load_engine.py:442-446`)

## Issue
- **ID:** `SEC-2B-01` (`Must Fix`, #1 in [Master Report](./00-master-report.md))
- **Symptom:** In single-process execution (`self.use_multiprocess == False`), `LoadEngine._consume_delta` (`backend/core/load_engine.py:445-446`) calculated `self.last_rss_mb` using `RAM_PER_VU_MB` (`0.20`) unconditionally, ignoring `self.browser_simulation` (`BROWSER_RAM_PER_VU_MB = 0.35`).
- **Impact:** Live `snapshot()["ram_mb"]` and persisted report `ram_mb` under-reported single-process Browser-weight VU memory usage by `0.15 MB/VU`, contradicting `system_limits.calculate_max_allowed_vus` and Dashboard RAM estimates.

## How it occurred
- When Browser-weight mode (`BROWSER_RAM_PER_VU_MB = 0.35`) was added to `system_limits.py`, `run_manager.py`, and `DashboardView.jsx`, the single-process estimation formula in `LoadEngine._consume_delta` kept hardcoding `RAM_PER_VU_MB` (`0.20`).

## How it was solved
- **Plan:** [`SEC-2B-01-single-process-browser-ram.md`](./SEC-2B-01-single-process-browser-ram.md)
- Imported `BROWSER_RAM_PER_VU_MB` in [`backend/core/load_engine.py`](../../../backend/core/load_engine.py) and selected `per_vu_mb = BROWSER_RAM_PER_VU_MB if self.browser_simulation else RAM_PER_VU_MB` inside the single-process estimation branch of `LoadEngine._consume_delta`.
- Added [`test_single_process_browser_simulation_uses_browser_vu_ram_weight`](../../testing/unit/test_part4_load_engine_and_breakers.py) asserting `58.0 MB` for 40 standard VUs (`0.20/VU`) and `64.0 MB` for 40 Browser-weight VUs (`0.35/VU`).

## Testing
- `.venv\Scripts\python.exe -m pytest "supporting files/testing/unit/test_part4_load_engine_and_breakers.py" -q` → **exit `0`**: `25 passed, 1 warning in 20.70s`.
- `.venv\Scripts\python.exe "supporting files/testing/unit/verify_docs_integrity.py"` → **exit `0`**: `VERIFIED OK: 24 files, 103 production clauses, 5 palette tokens, all links valid.`

## Result
- **Status:** `Resolved` across unit tests and telemetry snapshots.
