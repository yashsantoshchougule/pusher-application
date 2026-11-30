# Feature 03 — Load Engine Scaling, Traffic Modes & API Journey Builder

## Overview
High-throughput asynchronous HTTP load generator capable of scaling thousands of Virtual Users safely on bounded memory and CPU cores.

## Core Capabilities
1. **Multi-Process Worker Pool & Fast HTTP Transport (`load_engine.py`, `worker_process.py`, `http_runner.py`)**:
   - Uses `aiohttp` (`llhttp` C parser) paired with `uvloop` (Linux) or `winloop` (Windows, with safe stdlib fallback).
   - Splits high-VU runs (`>= 128 VUs`) across spawned worker processes (`WorkerRunner`), capped automatically by RAM (`_ram_worker_cap() = max(1, (ram_limit_mb - 120) // 85)`) so `<= 500 MB` runs never oversubscribe container/host memory.
   - Pre-allocates static headers, parsed URL targets, and cache-buster prefixes once per run; streams responses in `4 KB` chunks (`10 MB` hard abort cap, `512 B` error capture).
2. **Three Scheduled Traffic Modes (`calculate_active_vus`)**:
   - **Step-Ramp**: 5 equal progression phases (`20% -> 40% -> 60% -> 80% -> 100%`) gated on zero-poll `asyncio.Event` wakeups (`_vu_wake_event`) so dormant VUs consume 0 CPU wakeups.
   - **Sudden Rush**: 3-second warm-up (`10%`, min 10 VUs) followed by immediate `100%` surge.
   - **Steady Crowd**: Immediate `100%` target load with initial startup micro-staggering (`64`–`250` slots) to prevent SYN/connect bursts.
3. **Cache-Buster Randomizer**:
   - Supports `?_cb=<run_epoch>_<vu>_<seq>`, `{{random_int(min, max)}}`, and `{{uuid}}` substituted per request iteration.
4. **Multi-Step API Journey Builder (`journey_router.py`, `journey_service.py`, `ApiBuilderView.jsx`)**:
   - Chains sequential steps (`GET`/`POST`/`PUT`/`DELETE`, `< 4 KB` JSON payloads, expected exact HTTP status checks, variable extraction like `{{token}}`) across lightweight async coroutines.
   - Interactive **Live Dry Run** with stop control; sensitive inputs remain in transient tab memory rather than persisting plaintext secrets to DB reports.
5. **Concurrent Multi-Tenant Admission (`RunManager`, `system_router.py`, `load_router.py`)**:
   - Validates `ram_limit_mb` (`51 MB`–`4,096 MB`, bounded by `75%` effective container/host RAM), VU capacity (`floor((ram - 50) / 0.20)`), `70%` OS FD cap, and shared multi-tenant VU + RAM reservations before launching.
   - Allows five admitted load-test starts per account in a rolling 24-hour window. Dashboard and API Builder load runs share the quota. Dry runs do not consume slots. Stopping a test or archiving its report leaves its start in the quota.
   - Non-blocking DB writes via `db_async.py`.

## Key Endpoints & Views
* `GET /api/system/limits` · `GET/POST /api/traffic/config` · `POST /api/load/start` · `POST /api/load/stop`
* `GET /api/journey` · `GET /api/journey/sandbox-defaults` · `POST /api/journey/save` · `POST /api/journey/dry-run` · `POST /api/journey/dry-run/stop`
