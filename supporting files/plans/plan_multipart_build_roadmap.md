# Multi-Part Build Roadmap: Pusher Multi-Tenant Cloud Web Application

> Governed by [`operational_directive_research_and_verification.md`](../rules/operational_directive_research_and_verification.md), [`architecture_and_standards.md`](../rules/architecture_and_standards.md), and [`production_readiness_103_clauses.md`](../rules/production_readiness_103_clauses.md).
> Reference baseline for reusable engine/UI logic (subject to all Web Application rule overrides): `C:\yash\projects\pusher`.

---

## Scale & Speed Architecture: 1,000–2,000+ Concurrent Users & Fast UX

Designed for **1,000–2,000+ active human operators** on the platform with **high-speed responsiveness** and horizontal scalability (`103` Clauses `#3`, `#14`, `#16`, `#23`, `#24`, `#29–#33`, `#83`):

1. **Separated Stateless Control Plane vs. Load Worker Tier (`#23`, `#30`):**
   - **Stateless API Replicas (Auth, Verify, History, Reports, Profile, PDF):** Auto-scale horizontally across `N` instances behind the load balancer. Active load runs on worker nodes never slow down login, browsing, or reports for other users.
   - **Dedicated / Sticky Load Worker Pool (`RunManager`):** Executes active load runs (`aiohttp` + `uvloop`/`winloop`, `4 KB` chunk discard) on isolated capacity-guarded worker nodes (`min(psutil, cgroup) * 0.75 <= 4096 MB`), with sticky/node-aware routing for `/api/load/ws` and `< 200 ms` Emergency Stop plus an explicit fair-use queue & per-tenant caps (`#83`).
2. **Database & Cache Speed at 1,000–2,000+ Users (`#1–#3`, `#14`, `#16–#17`):**
   - **Supabase Transaction Pooler (PgBouncer) + `asyncpg`:** Bounded per-instance pools (`statement_cache_size=0` for PgBouncer transaction mode) prevent connection exhaustion under 2,000+ concurrent users.
   - **Zero-Roundtrip Auth & In-Memory Caches:** Cached JWKS keys (`3600s` TTL), `60s` DNS cache, cached `/api/system/limits`, single-query batched reports, and `< 25 KB` cursor-paginated history.
3. **Frontend Speed-to-Use (`#29`, `#31–#33`):**
   - **Edge CDN for Static Assets:** Immutable edge caching on `frontend/dist/` hashed chunks (strictly excluding `/api/*`), lazy route/view splitting (`<< 500 kB` chunks), and WebP/SVG assets.
   - **Zero-Waterfall Console UX:** Parallel initial data fetch (`Promise.all`), stale-while-revalidate view cache (invalidated on mutations), debounced URL/search inputs, and O(1) 1s WebSocket telemetry frames.
   - **Linux `nofile` (`>= 65,536`):** Raised in container runtime so concurrent sockets never hit Docker's `1,024` default ceiling.

---

## Execution Order & Dependency Map

```text
Part 0 (Repo, Locks & Env)
  │
  ▼
Part 1 (Supabase PostgreSQL Schema, Migrations & Async Pool)
  │
  ├──► Part 2 (Control Plane, Auth, Profile & Cgroup/Host Quotas)
  │       │
  │       ├──► Part 3 (Target Verification, SSRF Pinning & 48h Guard)
  │       │       │
  │       │       └──► Part 4 (Load Engine, Traffic Modes, Journeys & Breakers)
  │       │               │
  │       │               └──► Part 5 (Telemetry, Crash Diagnosis, History & Vector PDF)
  │       │
  │       └──► Part 6 (App-Only 5-Color Dark React/Vite Frontend SPA)
  │
  ▼
Part 7 (Docker, Reverse Proxy, CI/CD, Staging & DR Drill)
```

---

## Part 0 — Repository, Environment, Governance & Lockfiles
* **Goal:** Establish a clean, secret-safe, reproducible workspace inside `C:\yash\projects\pusher web application` with zero code/test boundary leaks.
* **Deliverables:**
  - `.gitignore` blocking `.env*`, `*.db`, `*.sqlite*`, `.venv/`, `node_modules/`, `frontend/dist/`, `pusher_guard*.py`, logs, and heap dumps ([`github_workflow.md`](../rules/github_workflow.md)).
  - `.env.example` separating `PUSHER_MODE` (`local_dev` vs `production`), `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_SECRET_KEY` (backend only), `SUPABASE_JWKS_URL`, `PUSHER_OFFLINE_DEV=false`, and `ALLOWED_ORIGINS`.
  - Pinned `pyproject.toml`, `uv.lock`, `backend/requirements.txt`, `frontend/package.json`, and `frontend/package-lock.json` ([`team_collaboration.md`](../rules/team_collaboration.md)).
  - Empty modular directories: `backend/api/`, `backend/core/`, `migrations/versions/`, `frontend/src/{components,lib,pages,utils}`.
* **Rules & Clauses:** `#61`, `#62`, `#63`, `#68`, `#71`, `#73`; YAGNI exclusions (`#77–#82`, `#90`, `#91–#102`, no headless browsers).
* **Verification Gate:** `py "supporting files/testing/unit/verify_docs_integrity.py"` exits `0`; lockfiles resolve cleanly.

---

## Part 1 — Multi-Tenant PostgreSQL Schema, Migrations & Async DB Layer
* **Goal:** Replace prototype local SQLite (`pusher_runs.db`) with cloud-safe pooled Supabase PostgreSQL and versioned reversible migrations.
* **Deliverables:**
  - `migrations/versions/001_initial_schema.up.sql` & `001_initial_schema.down.sql` covering `user_profiles`, `active_target_state`, `guard_generation_log`, `issued_guards`, `revoked_guard_ids`, `traffic_config`, `journey_configs`, `journey_steps`, and `test_runs`.
  - Composite indexes (`(user_id, created_at DESC, run_id DESC)` on `test_runs`; `(user_id, generated_at)` on guard logs), `UNIQUE`/`FOREIGN KEY` constraints, UTC `TIMESTAMPTZ` columns, `deleted_at` soft deletes, and Supabase RLS policies.
  - `backend/core/db_pool.py` (bounded `asyncpg` pool) & `backend/core/database.py` (parameterized async PostgreSQL queries + `SELECT ... FOR UPDATE` transactions for `3/24h` guard quota and burn tombstones).
  - Isolated `tmp_path` SQLite test adapter strictly gated to `PUSHER_MODE=local_dev` unit tests.
* **Rules & Clauses:** `#1–#15`, `#22`, `#49`; [`architecture_and_standards.md`](../rules/architecture_and_standards.md) Clause A.
* **Verification Gate:** Forward + rollback + forward migration check; `pytest` verifying tenant isolation, row-locked concurrent guard quota safety, and refusal of SQLite in `production`.

---

## Part 2 — Control Plane Boot, Supabase Auth, Profile & Container RAM Quotas
* **Goal:** Stand up the hardened FastAPI control plane, Supabase JWT/JWKS verification, operator profile, and container-aware admission limits.
* **Deliverables:**
  - `backend/core/config.py`: `min(psutil_total_mb, cgroup_memory_limit_mb) * 0.75` (`<= 4096 MB`) reading Linux cgroup v2/v1 files; startup refusal in `PUSHER_MODE=production` when `PUSHER_OFFLINE_DEV=true` or Supabase/DB env vars are missing.
  - `backend/main.py`: Strict CORS (`X-Pusher-Device-ID` allowed, zero `*`), CSP & security headers, `/healthz` (liveness) vs `/readyz` (PostgreSQL pool ping), structured JSON logs with secret redaction, sanitized exception handlers.
  - `backend/core/{jwks_verifier.py,request_owner.py,security.py,supabase_admin.py,profile_service.py}` & `backend/api/{auth_deps.py,auth_router.py,profile_router.py,system_router.py}`:
    - `/api/auth/{health,me,verify-token,oauth/config}` matching [`01_auth_profile_and_multi_tenant_isolation.md`](../pusher%20features%20and%20details/01_auth_profile_and_multi_tenant_isolation.md).
    - `/api/profile` (`GET`, `PUT` with `ge=51` MB RAM floor, `DELETE` operator account deletion).
    - `/api/system/limits` returning cgroup-aware caps, FD caps, and traffic schedule constants.
* **Rules & Clauses:** `#16`, `#19–#21`, `#34–#43`, `#48`, `#50–#58`, `#83–#85`; [`memory_management.md`](../rules/memory_management.md).
* **Verification Gate:** `pytest` covering JWT expiry/signature checks, prod misconfiguration fail-fast, cgroup RAM calculation, `51 MB` floor parity, `/healthz` + `/readyz`, and account deletion.

---

## Part 3 — Target Verification, SSRF Defense & 48h `pusher_guard.py` Lockbox
* **Goal:** Guarantee zero unverified external traffic and block all SSRF / DNS-rebinding vectors before any load test can start.
* **Deliverables:**
  - `backend/core/target_policy.py`: URL parser, obfuscated IP rejection, allowed port whitelist (`80, 443, 8080, 8443`), full private/loopback/metadata IP blocklist, and `local_dev`-only sandbox origin rules.
  - `PinnedSafeResolver` (+ `SSRFPinnedResolver` alias) & `_SSRFCheckedTCPConnector` in `backend/core/http_runner.py` (60s DNS cache, IP pinning with preserved `Host`/SNI).
  - `backend/core/target_service.py` & `backend/api/target_router.py`: `8 KB` Project Name auto-detector (`3.0s` timeout), 48h `pusher_guard.py` generation (`SHA-256`, `3/24h` transactional limit), `X-Pusher-Device-ID` binding, permanent `revoked_guard_ids` tombstone, challenge-response `/__pusher_verify`, and `Kill ID`.
* **Rules & Clauses:** `#8–#10`, `#17`, `#20`, `#53`, `#56`, `#60`, `#83`; [`target_verification.md`](../rules/target_verification.md); [`02_target_verification_ssrf_and_pusher_guard.md`](../pusher%20features%20and%20details/02_target_verification_ssrf_and_pusher_guard.md).
* **Verification Gate:** `pytest` covering obfuscated IPs, banned ports, DNS pinning, 48h expiry, 4th-in-24h `HTTP 429`, cross-device `HTTP 403` burn, and `production` sandbox lock.

---

## Part 4 — Multi-Process Load Engine, Traffic Modes, API Journeys & Safety Breakers
* **Goal:** Deliver bounded-memory, multi-tenant high-VU HTTP load execution with real-time circuit breakers and orphan abort protection.
* **Deliverables:**
  - `backend/core/http_runner.py`: `AiohttpLoadClient`, `uvloop`/`winloop` factory, `4 KB` chunk-discard (`10 MB` cap, `512 B` error preview), CDN edge-cache header detector.
  - `backend/core/worker_process.py` & `backend/core/load_engine.py`: Spawn-safe multi-process runner (`_ram_worker_cap()`), `RollingMetricsWindow` O(1) buckets, `_vu_wake_event`, Step-Ramp / Sudden Rush / Steady Crowd, Cache-Buster, host loop-lag guard (`>= 150ms` pause / `> 500ms` 5s abort), 15s WS disconnect guard, `< 200ms` Emergency Stop.
  - `backend/core/circuit_breakers.py`: Brake 1 (`5xx` & calibrated connection drops), Brake 2 (`429`/`403` WAF), Brake 3 (`p95`/timeout collapse).
  - `backend/core/run_manager.py`: Dual multi-tenant reservation (`reserved_other_vus` **and** `reserved_other_ram_mb` + per-tenant tier cap).
  - `backend/core/{journey_service.py,dry_run_control.py}` & `backend/api/{journey_router.py,load_router.py}`: Compiled steps, transient RAM-only secrets, Live Dry Run, `/api/load/ws`, and `local_dev`-only `/api/sandbox/*`.
* **Rules & Clauses:** `#18`, `#20–#26`, `#43–#46`, `#48`, `#60`, `#70`, `#83`; [`safety_limits.md`](../rules/safety_limits.md); [`03`](../pusher%20features%20and%20details/03_load_engine_scaling_and_traffic_modes.md) & [`04`](../pusher%20features%20and%20details/04_safety_circuit_breakers_and_emergency_stop.md).
* **Verification Gate:** `pytest` for all breakers, disconnect guard, `< 200ms` stop, multi-tenant VU+RAM `409`, `4 KB`/`10 MB` streaming, transient secrets; loopback benchmarks with `mock_target_server.py`.

---

## Part 5 — Telemetry, Crash Diagnosis, Cursor History & Vector PDF Reports
* **Goal:** Compute accurate whole-run metrics, root-cause failing endpoints, paginate history lightly, and export vector PDFs without blocking the API loop.
* **Deliverables:**
  - `backend/core/crash_diagnosis.py`: Per-endpoint/step failure counters and plain-English `crash_summary`.
  - `backend/core/report_service.py`: Single-query batched scorecard/report reads, `detect_knee_of_curve`, cursor-paginated history (`< 25 KB` page payload, excluding `timeseries_json`), `compare_two_runs`.
  - `backend/core/pdf_report_service.py`: `reportlab` vector PDFs (`run_in_executor`), styled to the locked 5-color system with Project Name, KPIs, Vector Health Chart + crash marker, and Failure Breakdown.
  - `backend/api/report_router.py`: `GET /api/history`, `GET /api/reports/{run_id}`, `POST /api/reports/compare`, sanitized `GET /api/reports/{run_id}/export`, `GET /api/reports/{run_id}/pdf`, soft delete / clone support.
* **Rules & Clauses:** `#2`, `#13–#15`, `#24`, `#82`, `#85`, `#99`; [`05_telemetry_crash_diagnosis_reports_and_pdf.md`](../pusher%20features%20and%20details/05_telemetry_crash_diagnosis_reports_and_pdf.md).
* **Verification Gate:** `pytest` for `< 25 KB` pagination, sanitized JSON exports, knee math, soft-delete filtering, and valid non-empty vector PDF output.

---

## Part 6 — App-Only 5-Color Dark Frontend Web Application (SPA)
* **Goal:** Build the authenticated React 18 + Vite console with zero marketing/website routes and strict adherence to the locked 5-color dark palette.
* **Deliverables:**
  - **6A — App Shell, Auth & Design System:**
    - `frontend/index.html` (`<meta name="robots" content="noindex">` on private routes), `index.css`, `tailwind.config.js` locking `#011425`, `#242424`, `#1F4959`, `#5C7C89`, `#FFFFFF` (status accents only on badges/alerts).
    - `ErrorBoundary.jsx`, `App.jsx` (**zero** `'website'` route; `/` routes to Auth Gate or Console; `/auth/forgot`, `/auth/recovery`, `/terms`, `/waf-setup` retained).
    - `LoginPage.jsx`, `AccountRecoveryPage.jsx`, `TermsPage.jsx`, `WafSetupPage.jsx`, `AuthFormPanel.jsx`, `AuthVisualPanel.jsx`.
  - **6B — Client Helpers & 7 Workspace Views:**
    - `frontend/src/lib/{supabaseClient,signIn,operatorApi,runMonitor,telemetry,targetInput,trafficProfile,journeyLaunch,passwordRecovery}.js` & `frontend/src/utils/*`.
    - `DashboardPage.jsx` + `OverviewBoxes.jsx`, `VerifyTargetView.jsx` (sandbox toggle hidden in `production`), `TrafficSetupView.jsx` (`min="51"` floor), `ApiBuilderView.jsx`, `TestHistoryView.jsx`, `ReportsView.jsx`, `ProfileView.jsx` (with data export + account deletion), `ProjectHealthChart.jsx`, `FailureDiagnosisCard.jsx`.
* **Rules & Clauses:** `#29`, `#31–#33`, `#39–#40`, `#50`, `#84–#90`; [`operational_directive_research_and_verification.md`](../rules/operational_directive_research_and_verification.md).
* **Verification Gate:** `node --test` unit/view suites in `supporting files/testing/unit/`, `npm --prefix frontend run build` (`0` errors, every chunk `< 500 kB`), and palette hex check.

---

## Part 7 — Containerization, Reverse Proxy, CI/CD & Disaster Recovery Drill
* **Goal:** Package immutable cloud artifacts, automate verification gates, and prove staging/DR readiness before production cutover.
* **Deliverables:**
  - `Dockerfile` (non-root user, `uvicorn` without `--reload`, health check) + reverse proxy configuration (same-origin HTTPS + WSS `>= 60s` timeout, static asset edge caching excluding `/api/*`).
  - `.github/workflows/ci.yml` running `verify_docs_integrity.py`, `pytest`, `node --test`, Vite `< 500 kB` build gate, and `pip-audit` / `npm audit`.
  - `CHANGELOG.md` + semantic versioning (`v1.0.0`) + staging deployment & Supabase restore drill record in `supporting files/`.
* **Rules & Clauses:** `#6`, `#7`, `#18`, `#19`, `#26`, `#30`, `#31`, `#36`, `#42`, `#61–#76`, `#103`.
* **Verification Gate:** Green CI run, staging `/healthz` & `/readyz` + live WSS load run, synthetic `2,000+ VU` benchmark, and documented PostgreSQL restore drill.
