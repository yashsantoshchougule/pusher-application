# Safety Limits, Circuit Breakers & Operational Guardrails

## 1. Safety-First Load Philosophy
A production multi-tenant load-testing web application must never act as a reckless DoS cannon or hang orphaned background loads when a browser closes. Pusher enforces real-time automated circuit breakers, host-starvation checks, and instant dual-channel abort paths.

---

## 2. Automatic Safety Circuit Breakers (`CircuitBreakers`)

Every response stream, timeout, and network drop feeds the live safety monitor:

### Brake 1: Target Crash Breaker (`5xx` & Network Drops)
* **Strict Consecutive `5xx` Server Failures**: Stops immediately on **5 consecutive HTTP `5xx` responses** (`500`–`599`), protecting crashing backends and database pools at any VU scale.
* **High-Concurrency Connection-Drop Tolerance**: Transient connection resets (`status == 0`, non-timeout) scale tolerance cleanly (`5` drops when `target_vus < 64`, scaling via `min(40, max(10, target_vus // 40))` at high concurrency) so un-staggered TCP burst handshakes do not cause false aborts while true rolling failures still trip.
* **Rolling Error Ratio Breaker**: Trips if `> configured max_error_pct` (configurable up to **25%** hard cap) in a rolling 5-second window, **gated by a minimum sample floor of `>= 20` completed responses** to avoid 1-request cold-start false positives.
* **Worker Calibration Clauses**: High-VU workers apply startup micro-staggering (`64`–`250` slots) and unbiased `4:1` / initial sample forwarding to prevent coordinator skew.

### Brake 2: Firewall / WAF & Rate-Limit Breaker (`429` / `403`)
* **HTTP `429` Surge**: Trips on **3 `HTTP 429` responses within 3 seconds** to prevent operator/server IP blacklisting.
* **HTTP `403` WAF Signatures**: Inspects headers (`cf-ray`, `cf-chl-bypass`, `x-amzn-errortype`, `x-akamai-transformed`, `x-datadome`) and first `512 B` body preview (`Cloudflare Ray ID`, `Attention Required!`, `AWS WAF`, `Access Denied`) and aborts with firewall remediation advice.

### Brake 3: Latency & Timeout Collapse Breaker
* **Request Timeout Deadline**: Bounded `2.0s`–`10.0s` (default `5.0s`).
* **Trip Conditions (after `>= 20` completed responses)**:
  - Rolling `p95` latency stays above `min(user_p95_ceiling_ms, 8000 ms)` continuously for **3.0s** when a strict break ceiling (`1,000`–`8,000 ms`) is selected (or notes and marks high latency red without aborting in default **`Note only`** mode), **OR**
  - More than **30%** of requests time out.

---

## 3. Host Health & Orphan Protection Clauses

### Clause A: Host Event-Loop Starvation Guard
* Samples coordinator/worker loop lag on a lightweight **500 ms** heartbeat.
* **Lag Warning (`>= 150 ms`)**: Pauses scaling / alerts the operator cleanly without blaming target latency on host CPU saturation.
* **Severe Starvation (`> 500 ms` sustained `>= 5s`)**: Trips cleanly (`Host event-loop starvation`) so distorted timing numbers are never misreported as target performance.

### Clause B: Client Disconnect Guard (`15s` Auto-Abort)
* Active browser-monitored runs register their WebSocket watcher per `(owner_id, run_id)`.
* If the operator's last WebSocket disconnects (browser closed or network lost), a **`DISCONNECT_GRACE_SECONDS = 15.0`** watchdog starts.
* Unless a WebSocket reconnects or `/api/load/status` polls keepalive within `15s`, the run auto-aborts (`STOPPED (CLIENT_DISCONNECTED)`).
* Headless API / automated test runs that never attach a WebSocket remain unaffected.

### Clause C: `< 200 ms` Emergency Stop & Drain
* Dual-channel UI stop (`POST /api/load/stop` + immediate UI stopping state) sets `_stop_event` and multiprocessing `_mp_stop_event`, cancels active worker tasks, closes HTTP client connectors, flushes final metrics, and records verdict cleanly as `MANUAL_ABORT` before permitting a new run.

---

## 4. Intelligent CDN Cache Detector
To prevent users from benchmarking Cloudflare/Vercel/CloudFront edge caches instead of their real origin server:
* Inspects live response headers in `AiohttpLoadClient.is_cdn_cache_hit()` (`cf-cache-status: HIT`, `x-vercel-cache: HIT`, `x-cache` containing `HIT`, or `x-fastly-request-id` + positive `x-cache-hits`).
* If `total_requests >= 20` and `cache_hit_pct > 50.0%`, sets `cdn_cache_warning = True` in live telemetry, persists it to run reports, and displays an amber warning banner advising Cache Buster activation (`{{random_int}}`, `{{uuid}}`).
