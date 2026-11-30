# Feature 04 — Safety Circuit Breakers, Disconnect Guard & Emergency Stop

## Overview
Protects operator infrastructure, IP reputation, and host stability by detecting target collapse, edge firewall blocks, host CPU starvation, client abandonment, and edge-cached false results automatically.

## Core Capabilities
1. **Brake 1 — Target Crash Breaker (`circuit_breakers.py`)**:
   - **HTTP `5xx`**: Strictly stops on **5 consecutive 5xx responses** or rolling 5-second `5xx` ratio exceeding `max_error_pct` (max `25%`) once `>= 20` samples arrive.
   - **High-VU Connection-Drop Calibration**: Transient connection resets (`status == 0`, non-timeout) allow `5` consecutive failures below `64 VUs` and scale via `min(40, max(10, target_vus // 40))` at high VUs, preventing false socket-handshake trips while keeping rolling ratio active.
2. **Brake 2 — WAF & Rate-Limit Breaker**:
   - Trips on **3 `HTTP 429` responses inside 3 seconds** or `HTTP 403` carrying recognized firewall headers (`cf-ray`, `cf-chl-bypass`, `x-amzn-errortype`, `x-akamai-transformed`, `x-datadome`) / body signatures within the first `512 B`.
3. **Brake 3 — Latency & Timeout Collapse Breaker**:
   - Enforces configurable per-request timeouts (`2.0s–10.0s`, default `5.0s`) and aborts after `>= 20` requests if rolling `p95` stays above configured ceiling (`max 8,000 ms`) continuously for `3.0s` (transient spikes that recover reset cleanly) or timeouts exceed `30%`.
4. **Host Event-Loop Lag Guard & Memory Monitor**:
   - Pauses scaling above `>= 150 ms` loop lag and aborts cleanly if loop starvation exceeds `> 500 ms` for `5s` or live RSS exceeds `ram_limit_mb`.
5. **15-Second Client Disconnect Guard (`DISCONNECT_GRACE_SECONDS = 15.0`)**:
   - Tracks WebSocket watcher presence per `(owner_id, run_id)` and `/api/load/status` HTTP polling keepalives.
   - Automatically aborts watched runs (`STOPPED (CLIENT_DISCONNECTED)`) if all tabs drop without reconnect or poll within `15s`, while leaving headless API runs unaffected.
6. **Emergency Stop (`< 200 ms`) & Simulated Fault Probe**:
   - `POST /api/load/stop` cancels coordinator/worker tasks immediately and records `MANUAL_ABORT`. `POST /api/load/simulate-spike` exercises trip handling safely.
7. **CDN Edge-Cache Detector (`is_cdn_cache_hit`)**:
   - Inspects `cf-cache-status: HIT`, `x-vercel-cache: HIT`, `x-cache: *HIT*`, and Fastly `x-fastly-request-id` + `x-cache-hits > 0`. Sets `cdn_cache_warning = true` when `cache_hit_pct > 50%` over `>= 20` requests and displays an amber alert banner in Dashboard & Reports.
