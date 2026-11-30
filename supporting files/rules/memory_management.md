# Memory Management, Container Caps & Multi-Tenant Resource Rules

## 1. Golden Memory Rule (Cloud & Multi-Tenant Reality)
In RampPilot's PC-based `local_app` runtime (`This PC`), load-generation VUs execute inside the local FastAPI coordinator and worker processes on the operator's own PC (not in a hosted engine or inside browser tabs); in containerized verification topologies (`production`), VUs execute inside the backend server / worker tier. Without strict admission, chunk discarding, and OS/container memory guards, heavy runs can exhaust system RAM or trigger an OS/container **OOMKill** crash.

---

## 2. Deterministic Memory Model & Admission Bounds

| Parameter | Enforced Value / Formula | Notes |
| :--- | :--- | :--- |
| **Base Engine Overhead** | `50 MB` | Coordinator event loop & baseline runtime state |
| **Per-VU RAM Footprint (Standard)** | `0.20 MB` (`200 KB`) | Bounded via `4 KB` chunk streaming & socket reuse |
| **Per-VU RAM Footprint (Browser-Weight)** | `0.35 MB` (`350 KB`) | Opt-in 6-wide HTML sub-resource burst, per-VU cookies (`<= 2 KB`), & compression |
| **Minimum RAM Limit Floor** | `51 MB` (Profiles & Load API aligned) | Enforced identically across `profile_router.py`, `profile_service.py`, `load_router.py`, and UI sliders |
| **Default RAM Ceiling** | `500 MB` (`2,250 Max VUs`) | Standard admission budget for single runs |
| **Maximum Software Ceiling** | `4,096 MB` (`4 GB`) | Hard upper bound per single run (`MAX_RAM_BUDGET_MB`) |
| **RAM Admission Formula** | $\text{Estimated RAM (MB)} = 50 + (\text{Active VUs} \times 0.20)$ | Computed before launch |
| **Max VUs Formula** | $\text{Max Allowed VUs} = \left\lfloor \frac{\text{Allocated RAM Limit MB} - 50}{0.20} \right\rfloor$ | Applied before worker spawn |

---

## 3. Container & Multi-Tenant Host Safety Clauses (Web App Upgrades)

### Rule 3.1: Linux Container Cgroup & Live Free Memory Detection (No Blind Host Over-Reporting)
On shared Docker/PaaS platforms (Render, Railway, Fly.io, Cloud Run, Kubernetes), `psutil.virtual_memory().total` often reports the underlying bare-metal node's RAM (e.g., `64 GB`) instead of the container's real memory quota (e.g., `1 GB` or `2 GB`), while local laptops fluctuate in live free RAM (`psutil.virtual_memory().available`).
* **Enforced Calculation**:
  $$\text{Effective Host RAM MB} = \min\!\left(\text{psutil\_total\_mb},\ \text{cgroup\_memory\_limit\_mb\_if\_present}\right)$$
  $$\text{Max Safe RAM Budget MB} = \min\!\left(4096,\ \left\lfloor \text{Effective Host RAM MB} \times 0.75 \right\rfloor,\ \text{available\_system\_ram\_mb}\right)$$
* Read `/sys/fs/cgroup/memory.max` (cgroup v2, ignoring `"max"`) or `/sys/fs/cgroup/memory/memory.limit_in_bytes` (cgroup v1) when running on Linux containers. In `local_app` (`This PC`) and `local_dev`, presets up to `Max Safe RAM Budget MB` (`2,048 MB`, `4,096 MB`) unlock dynamically whenever host total and free RAM support them, while the console displays **Test RAM** (distinguishing measured `worker_rss` from shared-process `estimated`), **PC RAM used**, and **PC RAM available** separately from the **Safe test budget**.

### Rule 3.2: Multi-Tenant Host-Wide VU **and** RAM Reservation (`RunManager`)
Checking only concurrent VUs is insufficient when multiple users select `2 GB`–`4 GB` runs simultaneously.
* **Both Quotas Enforced Before `engine.start()`**:
  1. `reserved_other_vus + requested_vus <= effective_host_fd_worker_cap` (otherwise `HTTP 409 Conflict`).
  2. `reserved_other_ram_mb + requested_ram_limit_mb <= max_safe_ram_mb` (with per-tenant tier cap in `production` mode so one user cannot monopolize shared capacity).
* **Isolated RSS Monitoring**: Each `LoadEngine` monitors its own spawned worker PIDs rather than letting User A's test falsely trip on User B's worker memory.

### Rule 3.3: Multi-Process Worker RAM Cap (`_ram_worker_cap`)
Spawning `N` Python worker processes (`WorkerRunner`) requires baseline interpreter memory per process (`MP_COORDINATOR_RESERVE_MB = 120`, `MP_WORKER_PROCESS_MB = 85`).
* Worker count is capped by:
  $$\text{ram\_worker\_cap} = \max\!\left(1,\ \left\lfloor \frac{\text{ram\_limit\_mb} - 120}{85} \right\rfloor\right)$$
* Whenever `ram_worker_cap < 2` (for example on `250 MB` micro runs), multi-process mode is skipped cleanly and the engine executes inside a single-process `AiohttpLoadClient` loop—preventing immediate startup OOM trips.

---

## 4. Strict Streaming, Socket & Collection Rules

1. **No Headless Browsers (`Rule 4.1`)**: Playwright, Puppeteer, Selenium, and Chromium processes are strictly prohibited inside the load engine (`100+ MB` per tab vs `~200 KB` async socket).
2. **4 KB Chunk-Discard Streaming (`Rule 4.2`)**: Response bodies are streamed via `iter_chunked(4096)` (`CHUNK_SIZE_BYTES = 4096`), byte counts accumulated, and chunks immediately dropped. Responses exceeding **`10 MB`** (`MAX_RESPONSE_BYTES`) abort cleanly (`OVERSIZED_RESPONSE`).
3. **512-Byte Error Previews (`Rule 4.3`)**: Capture at most the first `512` bytes on error / WAF inspection (`403`/`5xx`); never retain full `200 OK` HTML/JSON payloads in RAM.
4. **60s DNS Cache & Connection Pooling (`Rule 4.4`)**: Reuse TCP/TLS sockets via `aiohttp.TCPConnector` + `PinnedSafeResolver` with 60s DNS cache and Keep-Alive to prevent ephemeral port exhaustion.
5. **O(1) Telemetry Histograms (`Rule 4.5`)**: Latency distributions (`p50`, `p90`, `p95`, `p99`) use fixed-size millisecond buckets (`LATENCY_OVERFLOW_MS = 60_001`) + quantized 1-second rolling tenths slices (`< 5 MB` RAM total); never sort raw per-request float lists on telemetry ticks.
6. **Cross-Platform FD Ceiling (`Rule 4.6`)**: Enforce `70%` of OS file descriptor / socket capacity (`RLIMIT_NOFILE` on POSIX; soft/hard Windows socket ceiling `10,000` -> `7,000` safe max VUs).
7. **Compact Paginated History (`Rule 4.7`)**: `GET /api/history` summary rows exclude multi-thousand-point `timeseries_json` payloads so each 25-row page stays `< 25 KB`.
