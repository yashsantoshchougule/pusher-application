# Part 4 Walkthrough — Multi-Process Load Engine, Traffic Modes, API Journeys & Safety Circuit Breakers

**Status:** Complete & Verified
**Plan:** [`plan_part4_load_engine_and_breakers.md`](../plans/plan_part4_load_engine_and_breakers.md)
**Tests:** [`test_part4_load_engine_and_breakers.py`](../testing/unit/test_part4_load_engine_and_breakers.py)

---

## 1. What Was Built

1. **Automated Crash Diagnosis & Latency Histograms (`backend/core/crash_diagnosis.py`)**
   - Canonical latency histogram buckets (`b50` through `b_over` plus tail overflow interpolation) and canonical error code classification (`http_429`, `http_403`, `http_5xx`, `timeout`, `conn_reset`, `conn_refused`, `response_too_large`, `ssrf_blocked`, `ssl_error`).
   - Root-cause analyzer isolating failing API steps/parts (`first_failure_second`, `first_failure_vus`), host event-loop starvation, edge WAF throttling, 5xx crashes, and socket exhaustion.

2. **Three Non-Negotiable Safety Circuit Breakers (`backend/core/circuit_breakers.py`)**
   - **Target Server Overload (5xx / Socket Drops):** Trips at 5 consecutive 5xx responses, adaptive socket drops (`max(10, 25% of VUs)` below 2000 VUs; `max(500, 20% of VUs)` at `>= 2000 VUs`), or rolling error rate exceeding `min(max_error_pct, 25.0)` after `>= 20` requests.
   - **Edge Security / WAF / Rate Limiting (403 / 429):** Trips at `>= 3` HTTP 429 responses within 3 seconds, or HTTP 403 bodies carrying WAF signatures (`Cloudflare`, `CF-Ray`, `PerimeterX`, `DataDome`, `Akamai`, `AWS WAF`, `Sucuri`, etc.).
   - **Network Saturation & Latency Ceiling:** Trips when rolling request timeouts exceed `30%` or rolling p95 latency breaches `min(p95_ceiling_ms, 8000 ms)` after `>= 20` requests.

3. **Memory-Bounded HTTP Stream Client & CDN Detector (`backend/core/http_runner.py`)**
   - Added `AiohttpLoadClient` backed by `_SSRFCheckedTCPConnector` and `PinnedSafeResolver` (60s DNS cache TTL), isolated cookie jars, `4 KB` streaming `iter_chunked` discard loop, `10 MB` (`MAX_RESPONSE_BYTES`) hard abort, and strict `512 B` (`ERROR_PREVIEW_BYTES`) error snippet cap.
   - Added `is_cdn_cache_hit(...)` inspecting `CF-Cache-Status`, `X-Cache`, `X-Vercel-Cache`, `X-Fastly-Cache-Status`, `X-Cache-Hits`, and `Age`.

4. **Parameterized Multi-Step API Journeys (`backend/core/journey_service.py`)**
   - Pydantic step validator (up to 10 steps, `<= 256 KB` body guard), dotted JSON path extraction (`extract_json_path`), built-in dynamic tokens (`{{uuid}}`, `{{random_int(min, max)}}`, `{{vu_id}}`), and `{{extracted_var}}` chaining.
   - Dual Postgres/SQLite `JourneyStore` strips raw non-template `Authorization` headers and request bodies before persistence while allowing volatile runtime injection on start/dry-run.

5. **Worker Processes, LoadEngine & Dual-Quota `RunManager` (`backend/core/worker_process.py`, `backend/core/load_engine.py`, `backend/core/run_manager.py`)**
   - Implements all 6 traffic profiles (`steady_crowd`, `step_ramp`, `spike_test`, `stress_ladder`, `soak_run`, `capacity_rush`) across worker shards.
   - Worker and monitor loop-lag protection pauses VU scaling at `>= 150 ms` event-loop lag and aborts cleanly at `> 500 ms` sustained `>= 5 s`.
   - Zero-client WS disconnect guard auto-stops abandoned runs after 15 seconds; `emergency_stop()` completes in `< 200 ms`; `_finish_run()` records persistence failures to `failed_persistence_dlq`.
   - `RunManager` atomically enforces both `target_vus <= max_worker_vus` and `ram_limit_mb <= max_safe_ram_mb` (cgroup-aware `host_ram_snapshot()`) raising `409 Conflict` when saturated, production per-tenant caps (`422`), and Guard revocation stop hooks.

6. **Control & Telemetry Routers (`backend/api/load_router.py`, `backend/api/journey_router.py`, `backend/main.py`)**
   - Exposes `/api/traffic/config`, `/api/load/{start,stop,status,simulate-spike,ws}`, and `/api/journey/{,save,sandbox-defaults,dry-run,dry-run/stop}`.
   - Locks `/api/sandbox/*` and `/api/journey/sandbox-defaults` to `HTTP 404` when `PUSHER_MODE=production`, validates WebSocket `Origin` headers and JWT `exp` claims, and drains active runs during FastAPI lifespan shutdown.

---

## 2. Verification Summary

* `py "supporting files/testing/unit/verify_docs_integrity.py"` → **exit `0`** (`VERIFIED OK: 23 files, 103 production clauses, 5 palette tokens, all links valid.`)
* `uv lock --check` → **exit `0`** (`Resolved 74 packages in 1ms`)
* `uv run python -m pytest "supporting files/testing/unit" -q` → **exit `0`** (`34 passed, 7 warnings in 3.04s`)
* `uv run python -m pip_audit -r backend/requirements.txt` → **exit `0`** (`No known vulnerabilities found`)
