# System Architecture & Web Application Standards

> Governed by [`operational_directive_research_and_verification.md`](./operational_directive_research_and_verification.md) (4-Phase Workflow & Locked 5-Color Dark Palette).

---

## 1. Purpose & Application Scope (Strictly Web Application — Not a Website)
**Pusher Web Application** is an authenticated, multi-tenant load-testing and server capacity diagnostics **web application**.
* **No Website / Brochure Pages**: There is no marketing homepage, pricing brochure page, blog, SEO landing funnel, or static `website` view inside this application. Unauthenticated traffic routes directly to the **Application Sign-In Gate** (and `/auth/forgot`, `/auth/recovery`, `/terms` functional account routes).
* **Target Environment**: Engineered for RampPilot's PC-based local execution runtime (`PUSHER_MODE=local_app` — single loopback origin on `127.0.0.1` serving the compiled `frontend/dist` SPA alongside the local coordinator/workers running on `This PC`, preserving Supabase cloud sign-in while blocking hosted load fallback), isolated `PUSHER_MODE=local_dev` engineering verification, and containerized `PUSHER_MODE=production` hosted verification (`compose.yaml` / `Caddyfile`, outside the PC release path).

---

## 2. Production Cloud Web Application Topology

```text
┌──────────────────────────────────────────────────────────────────────────┐
│                 WEB APPLICATION CLIENT (React 18 + Vite)                 │
│  • Locked 5-Color Dark UI (#011425 / #242424 / #1F4959 / #5C7C89 / #FFFFFF)│
│  • App-Only Views: Login -> Dashboard / Verify / Traffic / API / History │
│  • Same-Origin HTTPS REST (/api/*) & WSS Telemetry (/api/load/ws)        │
│  • Lazy Route Code-Splitting (< 500 kB JS chunks, React ErrorBoundary)   │
└────────────────────────────────────┬─────────────────────────────────────┘
                                     │ HTTPS + WebSocket Upgrade (Origin Verified)
                                     ▼
┌──────────────────────────────────────────────────────────────────────────┐
│             FASTAPI MULTI-TENANT CONTROL PLANE (Production)              │
│  • Auth: Supabase JWT / JWKS + Google/GitHub OAuth (No secrets in FE)    │
│  • DB: Async Pooled PostgreSQL (Supabase) + Versioned Schema Migrations  │
│  • RunManager: Concurrent Multi-Owner Engine Registry & Host Quota Guard │
│  • Container-Aware RAM Guard (min(psutil, cgroup) * 0.75, max 4,096 MB)  │
│  • Health / Readiness Endpoints (/api/auth/health, /readyz)              │
└────────────────────────────────────┬─────────────────────────────────────┘
                                     │ IPC 1s Compact Histogram Deltas
                                     ▼
┌──────────────────────────────────────────────────────────────────────────┐
│           MULTI-PROCESS ASYNC LOAD ENGINE (Worker Pool)                  │
│  • aiohttp + llhttp + uvloop (Linux) / winloop (Windows)                 │
│  • PinnedSafeResolver (SSRF Blocklist + 60s DNS Cache, Anti-Rebinding)   │
│  • 4 KB Streaming Chunk Discard (10 MB Hard Cap, 512 B Error Preview)    │
│  • Crash / WAF / Latency Circuit Breakers & 15s Client Disconnect Guard  │
└──────────────────────────────────────────────────────────────────────────┘
```

---

## 3. Core Technology Stack & Constraints

| Layer | Enforced Standard | Deployment & Scaling Clause |
| :--- | :--- | :--- |
| **Frontend App** | React 18+, Vite, Tailwind CSS, Canvas/SVG Telemetry (`ProjectHealthChart`) | Strict route code-splitting (`< 500 kB` per chunk); React `ErrorBoundary` wrapping workspace views; zero secret env vars (`VITE_SUPABASE_ANON_KEY` only). |
| **Backend Control Plane** | Python 3.12+, FastAPI, Uvicorn (without `--reload` in production) | Strict `allowed_origins` CORS + `X-Pusher-Device-ID`; non-blocking async DB/IO (`asyncpg`/pooled driver or `asyncio.to_thread`). |
| **Load Transport Engine** | `aiohttp` (`llhttp` C parser) + `uvloop`/`winloop` | Persistent `Keep-Alive` connection pool; HTTP/2 where negotiated cleanly; zero headless browsers (Playwright/Puppeteer/Selenium strictly banned). |
| **Auth & Multi-Tenant DB** | Supabase Auth (JWT/JWKS) + Supabase PostgreSQL | Parameterized SQL only; Row-Level Security / `user_id` isolation on all tables (`active_target_state`, `test_runs`, `user_profiles`, `journey_configs`, `revoked_guard_ids`); UTC timestamps everywhere. |
| **Reporting & Exports** | JSON Scorecard Export + Vector PDF (`reportlab`) | Whole-run O(1) histogram metrics (`p50`, `p90`, `p95`, `p99`), per-endpoint `failure_breakdown`, knee-of-curve saturation detection. |

---

## 4. Multi-View Web Application Navigation (Read-Only Dashboard Separation)

All post-login functionality runs inside a 7-view authenticated workspace with zero duplicated forms:
1. **`1. Dashboard` (`OverviewBoxes`)**: Strictly read-only 3-box command overview + live `ProjectHealthChart`, editable pre-test `PROJECT NAME`, `START LOAD TEST` trigger, `< 200 ms` Emergency Stop, CDN Cache Warning banner, and post-run summary banner.
2. **`2. Verify Target` (`VerifyTargetView`)**: Origin URL + DNS validation, 8 KB Project Name auto-detector, SSRF check, 48-hour sealed `pusher_guard.py` download (`SHA-256` & `3/day` limit), Guard revocation (`Kill ID`), and `PUSHER_MODE=local_dev` Sandbox toggle (hidden in `production`).
3. **`3. Traffic Setup` (`TrafficSetupView`)**: Mode selector (`Step-Ramp`, `Sudden Rush`, `Steady Crowd`), RAM ceiling (`51 MB` floor to host-safe cap), VUs bounded by RAM & FD limits, Cache-Buster randomizer, safety thresholds (`p95_ceiling_ms`, `max_error_pct`, `request_timeout_sec`).
4. **`4. API Builder` (`ApiBuilderView`)**: Multi-step sequential request chains (`GET`/`POST`/`PUT`/`DELETE`), JSON body (`< 4 KB`), variable extraction (`{{token}}`), transient RAM credential handling, and bounded Live Dry Run.
5. **`5. Test History` (`TestHistoryView`)**: Cursor-paginated archive (`< 25 KB` page payload), search/mode/verdict filters, expandable inline `ProjectHealthChart` + Failure Diagnosis, 1-click Clone Config, Before-vs-After comparison selection, and PDF export.
6. **`6. Reports` (`ReportsView`)**: Deep capacity scorecard (`Recommended Load`, `Peak Throughput`, `P95 Latency`, `Verdict`), knee-of-the-curve breakdown, Before-vs-After delta comparison, JSON & Vector PDF export.
7. **`7. Operator Profile` (`ProfileView`)**: Persistent operator metadata, default concurrency & RAM (`>= 51 MB`) preferences, device fingerprint display, and session sign-out controls.

---

## 5. Additional Deep-Research Web Application Clauses

### Clause A: Stateless Container Persistence & Zero Ephemeral Loss
Unlike a single-PC app storing SQLite on local disk (`backend/pusher_runs.db`), production cloud containers restart on deploys and autoscaling.
* All durable state (`test_runs`, `active_target_state`, `revoked_guard_ids`, `guard_generation_log`, `user_profiles`, `journey_configs`) **MUST** reside in managed PostgreSQL (Supabase) with connection pooling and zero local ephemeral disk dependency in `PUSHER_MODE=production`.

### Clause B: Same-Origin Proxy & WebSocket Upgrade Discipline
* Production deployments MUST serve the SPA and reverse-proxy `/api/*` HTTP + `/api/load/ws` WebSocket connections over the same HTTPS origin (preserving `Host`, `X-Forwarded-For`, `X-Pusher-Device-ID`, and `Upgrade: websocket` headers with idle timeout `>= 60s`).

### Clause C: Privacy-First Credential Handling
* Target API headers, cookies, login payloads, and target URL query parameters used inside load journeys MUST exist **only in volatile process RAM** during active test execution or active tab dry runs—never logged cleanly, cached, or persisted into PostgreSQL/reports.

### Clause D: Clean Coding & Dependency Standards
* Python 3.12+ and Node 20/24 LTS; zero wildcard CORS (`*`), zero unpinned critical dependencies, zero duplicate business logic across REST routers and worker processes.
