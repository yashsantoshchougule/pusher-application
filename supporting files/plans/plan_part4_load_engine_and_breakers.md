# Part 4 Implementation Plan — Multi-Process Load Engine, Traffic Modes, API Journeys & Safety Circuit Breakers

## Goal
Implement the complete, memory-bounded, multi-process load engine, six traffic shaping profiles, parameterized multi-step API journey execution with transient secret handling, HTTP stream discard & 512-byte error preview guards, three non-negotiable circuit breakers, dual VU + RAM multi-tenant capacity reservation, WebSocket telemetry fanout with origin/JWT-expiry guards, and `< 200 ms` emergency stop.

## Modules & Endpoints

| Target File | Responsibility | Key Rules & Guarantees |
| :--- | :--- | :--- |
| `backend/core/crash_diagnosis.py` | Histogram percentiles, canonical error classification, automated crash diagnosis | Exact `LATENCY_HISTOGRAM_BUCKETS`, bottleneck diagnosis across HTTP 5xx, 429, 403 WAF, timeouts, sockets |
| `backend/core/circuit_breakers.py` | Pure-logic evaluation for the 3 mandatory circuit breakers | 5x 5xx / scaled conn drops / rolling `> min(max_error_pct, 25.0)` error pct; 3x 429 in 3s / 403 WAF; `> 30%` timeout or `p95 > min(p95_ceiling_ms, 8000)` |
| `backend/core/http_runner.py` | Append `AiohttpLoadClient` and CDN cache detector | `_SSRFCheckedTCPConnector` + `PinnedSafeResolver`, `4 KB` chunked discard loop, `10 MB` abort cap, `512 B` error preview cap, Cloudflare/Vercel/Varnish header detection |
| `backend/core/journey_service.py` | Pydantic step validator, template substitution, transient secret hygiene, dry-run runner, dual DB adapter | Supports `{{var}}`, `{{vu_id}}`, `{{uuid}}`, `{{random_int(min, max)}}`, strict `<= 256 KB` body validation, zero secret persistence in DB/logs |
| `backend/core/worker_process.py` | Spawned child-process VU coroutine runner (`_ProcessWorkerRunner` & `run_worker_process`) | Bounded delta queues, loop-lag pause (`>= 150 ms`) & starvation abort (`> 500 ms` for `5 s`), worker guard expiry stop |
| `backend/core/load_engine.py` | `LoadEngine`, `RollingMetricsWindow`, `calculate_active_vus`, WS broadcaster, 15s disconnect guard | `< 200 ms` emergency stop, `15 s` zero-WS grace watchdog, async Postgres/DLQ persistence via `save_run` / `record_dlq` |
| `backend/core/run_manager.py` | Multi-tenant concurrency & resource scheduler | Dual quota lock (`target_vus` AND `ram_limit_mb`) using `host_ram_snapshot()` (cgroup-aware), `HTTP 409` on saturation, per-tenant `production` caps (`422`), hooks `register_guard_stop_hook` |
| `backend/api/load_router.py` | Traffic config, `/api/load/{start,stop,status,simulate-spike,ws}`, `local_dev`-only `/api/sandbox/target` | Rejects sandbox in `production` (`404`), validates `51..4096 MB` RAM & active un-burned Guard ID, authenticates WS + enforces allowed `Origin` & JWT expiry |
| `backend/api/journey_router.py` | `/api/journey/{,sandbox-defaults,save,dry-run,dry-run/stop}` + `local_dev`-only sandbox auth/cart/checkout | Rejects `/api/journey/sandbox-defaults` and `/api/sandbox/*` with `404` when `PUSHER_MODE=production` |
| `backend/main.py` | Mount `load_router` and `journey_router`; stop active runs cleanly during lifespan shutdown | Graceful shutdown calls `await run_manager.stop_all()` before closing Postgres pool |
| `supporting files/testing/unit/test_part4_load_engine_and_breakers.py` | Unit + loopback HTTP/WebSocket tests for Part 4 | Verifies all 3 breakers, loop-lag pause/abort, 15s disconnect guard, `<200ms` stop, dual VU+RAM `409`, `4 KB`/`10 MB`/`512 B` caps, `{{uuid}}`/`{{random_int}}`, secret hygiene, `production` sandbox lock, and WS origin/JWT expiry |

## Verification Gate
1. `py "supporting files/testing/unit/verify_docs_integrity.py"`
2. `uv lock --check`
3. `uv run python -m pytest "supporting files/testing/unit" -q`
4. `uv run python -m pip_audit -r backend/requirements.txt`
