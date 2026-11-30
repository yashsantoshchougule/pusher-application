# RampPilot Part 1 Result — Explicit PC-Based Local Runtime

**Status:** **Verified**

**Goal:**

> Implement and verify Part 1 of RampPilot's PC-based runtime. Prove that the installed-app launch path, load engine, workers, dry runs, status, telemetry, Stop, and RAM measurements run on the operator's laptop or PC, with no automatic fallback to a hosted load engine. Preserve the path for Supabase sign-in and owner-scoped cloud database storage of completed results. Finish Part 1 only after its acceptance checks pass. Then stop and report the evidence.

Specification reference: [ramppilot-local-runtime.md](ramppilot-local-runtime.md) · Task specification: [ramppilot-part-01-task.md](ramppilot-part-01-task.md).

**Scope boundary:** This result certifies **Part 1 only** (PC-based execution runtime, single-origin loopback launcher, zero hosted fallback, accurate `This PC` RAM telemetry, and preservation of cloud sign-in/result-storage boundaries). Owner-scoped cloud result contract/migrations (**Part 2**), durable unsaved retry/history (**Part 3**), and Windows installer/clean-machine packaging (**Part 4**) remain separate tasks.

---

## Key File & Code Changes

### Launcher, Loopback Proxy & Hosted Topology Separation

- [Launch Pusher.cmd](../../../Launch%20Pusher.cmd) & [launch-app.vbs](../../../frontend/scripts/launch-app.vbs): Invoke `node "frontend\scripts\dev-full.mjs" --local --app --wait-window --log` (replacing `--auto`).
- [dev-full.mjs](../../../frontend/scripts/dev-full.mjs):
  - Rejects implicit `--auto` even when `DATABASE_URL` is configured in `.env`.
  - Adds explicit `--local` mode: launches a single loopback FastAPI service (`127.0.0.1:3000` by default or `PUSHER_LOCAL_PORT`) with `PUSHER_MODE=local_app`, `PUSHER_OFFLINE_DEV=false`, `PUSHER_REQUIRE_POSTGRES=false`, `PUSHER_SERVE_UI=true`, cleared `DATABASE_URL`/`SUPABASE_SECRET_KEY`, and per-user app-data paths (`%LOCALAPPDATA%\RampPilot` or `PUSHER_APP_DATA_DIR`), builds `frontend/dist` automatically when stale, verifies running instance mode (`mode === local_app`, `execution_location === 'local_pc'`), and uses synchronous `taskkill /PID ... /T /F` on Windows stop.
  - Keeps `--dev` (`npm --prefix frontend run dev:full`) and `--offline` cleanly separated under `PUSHER_MODE=local_dev`.
- [frontend/package.json](../../../frontend/package.json): Sets `"dev:full": "node scripts/dev-full.mjs --dev"` and adds `"app:local": "node scripts/dev-full.mjs --local"`.
- [vite.config.js](../../../frontend/vite.config.js): Enforces `assertLoopbackOrigin()` on `PUSHER_DEV_API_ORIGIN`, rejecting any non-loopback proxy target.
- [compose.yaml](../../../compose.yaml), [compose.split.yaml](../../../compose.split.yaml), [Caddyfile](../../../Caddyfile): Explicitly annotated as hosted/container verification configurations outside RampPilot's PC-based local execution path.

### Backend Local Runtime & Safety Boundaries

- [config.py](../../../backend/core/config.py): Adds `local_app` to `VALID_PUSHER_MODES`, `execution_location`, `runtime_profile`, `serve_ui`, `app_data_dir`, `default_app_data_dir()`, and `resolved_sqlite_path()` (`%LOCALAPPDATA%\RampPilot\local_runtime.db`). Forces `uses_postgres = False` in `local_app` (never inferred from `.env` `DATABASE_URL`), refuses `PUSHER_OFFLINE_DEV=true` / `PUSHER_REQUIRE_POSTGRES=true`, requires loopback `HOST` and loopback-only `ALLOWED_ORIGINS`, and does not require `SUPABASE_SECRET_KEY`.
- [main.py](../../../backend/main.py): Serves compiled `frontend/dist/` assets and SPA entry routes (`/`, `/auth/forgot`, `/auth/recovery`, `/terms`, `/assets/*`, `/auth-art/*`, `/pusher.*`) from the single loopback origin in non-production when `local_app` or `PUSHER_SERVE_UI` is active, applies strict UI CSP (`default-src 'self'`, local WS + configured Supabase origin) while keeping API routes on `default-src 'none'`, and includes `runtime` and `execution_location` on `/healthz`, `/readyz`, and `/api/session`.
- [auth_deps.py](../../../backend/api/auth_deps.py): Enforces real JWT authentication in `local_app` (`offline_connection()` strictly restricted to `local_dev` + `PUSHER_OFFLINE_DEV=true`).
- [target_policy.py](../../../backend/core/target_policy.py), [target_service.py](../../../backend/core/target_service.py), [target_router.py](../../../backend/api/target_router.py), [load_router.py](../../../backend/api/load_router.py), [journey_router.py](../../../backend/api/journey_router.py): Preserves SSRF validation, 48h `pusher_guard.py` device locks (`local_app` & `production`), WS origin allowlists, and `404`/disabled sandbox lock in `production` while allowing authorized loopback sandbox fixtures in `local_dev` and `local_app`.
- [system_limits.py](../../../backend/core/system_limits.py), [system_router.py](../../../backend/api/system_router.py), [load_engine.py](../../../backend/core/load_engine.py): Reports `"scope": "pc"`, `"source_label": "This PC"`, `"execution_location": "local_pc"`, `"pc_used_ram_mb"`, plus `"coordinator_pid"`, `"worker_mode"`, and `"worker_pids"` (omitted in `production`), distinguishing `"worker_rss"` from `"estimated"` and latching transient P95 SLA exceedances cleanly.

### Frontend No-Fallback Outage Handling & `This PC` RAM Readout

- [operatorApi.js](../../../frontend/src/lib/operatorApi.js): Enforces relative same-origin loopback paths via `assertLocalApiPath()` and tags network errors and `503 backend_unavailable` as `error.code = 'local_engine_unavailable'`.
- [runMonitor.js](../../../frontend/src/lib/runMonitor.js): Tracks `opened` per WebSocket so closed failed connections report `'Unavailable'` without `'Polling'` flicker and resume cleanly when live frames arrive.
- [consoleState.js](../../../frontend/src/lib/consoleState.js): Adds `engineReady()`, `isLocalPcRuntime()`, `deriveMemoryReadout()`, `isP95Exceeded()`, and `p95ExceededNote()`.
- [App.jsx](../../../frontend/src/App.jsx): Keeps local engine connectivity errors on `/api/session` distinct from Supabase authentication state.
- [WorkspaceMemory.jsx](../../../frontend/src/components/WorkspaceMemory.jsx) & [index.css](../../../frontend/src/index.css): Renders **Execution host** (`This PC`), **Test RAM** (`0 MB` idle/stopped, `est.` only when not `worker_rss`), **PC RAM used**, and **PC RAM available**, immediately resetting to **Unavailable** with zero stale numbers on service loss.
- [Workspace.jsx](../../../frontend/src/pages/Workspace.jsx), [DashboardView.jsx](../../../frontend/src/pages/workspace/DashboardView.jsx), [TrafficView.jsx](../../../frontend/src/pages/workspace/TrafficView.jsx), [JourneyView.jsx](../../../frontend/src/pages/workspace/JourneyView.jsx): Gate Start, Save & launch, Dry run, and Simulate safety stop on `engineAvailable`, show explicit non-fallback local unavailability banners, label `This PC` execution, and separate `PC RAM available` from `Safe test budget`.

### Documentation & Regressions

- [README.md](../../../README.md): Rewritten as clean UTF-8 (removing trailing UTF-16LE NUL bytes) documenting `--local` (`local_app`), `--dev`/`--offline` (`local_dev`), and hosted Compose verification.
- [architecture_and_standards.md](../../rules/architecture_and_standards.md) & [memory_management.md](../../rules/memory_management.md): Updated for `local_app` (`This PC`, single loopback origin, `PC RAM used` / `PC RAM available`) while keeping all 5 palette tokens and production rules intact.
- Regressions added/updated in [test_part1_local_runtime.py](../../testing/unit/test_part1_local_runtime.py), [test_operations.py](../../testing/unit/test_operations.py), [test_part2_control_plane_auth.py](../../testing/unit/test_part2_control_plane_auth.py), [test_console.mjs](../../testing/unit/test_console.mjs), and [check_local_runtime.mjs](../../testing/verification/check_local_runtime.mjs).

---

## Baseline & Environment Notes

- **Baseline established prior to Part 1 edits:** Python unit suite ran `87 passed, 1 skipped` (`test_native_postgres.py` skipped when `PUSHER_TEST_POSTGRES_DSN` is unset); `test_console.mjs` passed `17/17`; `check_proxy_outage.mjs` passed; `vite build` succeeded; `smoke_operator_console.mjs` initially failed on default port `31682` due to pre-existing orphaned processes (`PID 33600` on `31682`, `PID 20672` on `31683`) and passed (`1927` requests) once assigned free ports `34182`/`34183`.
- **Docker / local Postgres / Caddy availability on this workstation:** `docker info` exited `1` (Docker Desktop Linux engine daemon not running) and standalone `psql`/`caddy` binaries are not installed on `PATH`, so [test_native_postgres.py](../../testing/unit/test_native_postgres.py) was skipped for lack of `PUSHER_TEST_POSTGRES_DSN`. Compose YAML interpolation was validated statically via `docker compose -f compose.yaml -f compose.split.yaml config -q` (`exit 0` with `PUSHER_DOMAIN=console.example.invalid`), and PostgreSQL schema/privilege/ownership parity ran locally via [test_part1_database_and_migrations.py](../../testing/unit/test_part1_database_and_migrations.py) (`18 passed`) and PGlite [check_database_access.mjs](../../testing/verification/check_database_access.mjs) (`PGlite checked 8 paired migrations, role privileges, ownership, and rollback`).

---

## Acceptance Criteria & Verification Results

| Check | Expected | Observed Result | Status |
| :--- | :--- | :--- | :--- |
| **Launch path** | Supported local entry point starts backend on `127.0.0.1`, refuses `--auto`, ignores `.env` `DATABASE_URL`, rejects non-loopback Vite proxy targets, and tears down cleanly | [check_local_runtime.mjs](../../testing/verification/check_local_runtime.mjs) & [test_part1_local_runtime.py](../../testing/unit/test_part1_local_runtime.py): verified `--auto` error with `DATABASE_URL`, verified Vite rejects `https://hosted.example.invalid`, verified `--local` spawned `.venv\Scripts\python.exe -m backend.main` listening on `127.0.0.1:<port>` with `/healthz` (`mode: local_app`, `execution_location: local_pc`), `/readyz` (`database: local_app_fixture`), HTML+JS+CSP, second-launcher reuse, and clean listener teardown | **Pass** |
| **Actual execution** | Local coordinator & workers execute authorized loopback dry-run, load start, active status, WebSocket connect + reconnect, Stop, and completion | [test_part1_local_runtime.py](../../testing/unit/test_part1_local_runtime.py) (`test_live_local_pc_execution_ws_reconnect_ram_and_safety_boundaries`): verified live `uvicorn` listener on `127.0.0.1` PID, `/api/target/verify`, `/api/journey/dry-run`, `/api/load/start`, WebSocket stream + reconnect, `/api/load/status` (`coordinator_pid == os.getpid()`, spawned multiprocess `worker_pids`, shared-process mode), fixture HTTP counter increment, and `/api/load/stop` -> `COMPLETED` / `STOPPED` | **Pass** |
| **No cloud fallback** | Stopped local service disables launch controls and shows clear unavailability without contacting any hosted execution endpoint | [check_proxy_outage.mjs](../../testing/verification/check_proxy_outage.mjs) (`503 backend_unavailable`), [test_console.mjs](../../testing/unit/test_console.mjs) (`operatorRequest` `local_engine_unavailable`, single local fetch call), and live Chrome verification on `http://127.0.0.1:34782/` after stopping port `34783` (`Start load test now` and `Save & launch` disabled, `503 backend_unavailable`, zero external fallback requests) | **Pass** |
| **RAM display** | Shows **Execution host** (`This PC`), **Test RAM** (`0 MB` idle/stopped, `est.` vs `worker_rss`), **PC RAM used**, **PC RAM available** separate from **Safe test budget**, and **Unavailable** without stale values on service loss | [test_console.mjs](../../testing/unit/test_console.mjs) (`deriveMemoryReadout`), [test_operations.py](../../testing/unit/test_operations.py), [test_part1_local_runtime.py](../../testing/unit/test_part1_local_runtime.py), plus live Chrome screenshots in pre-outage (`This PC`, `0 MB`, live MBs, separated `Safe test budget`) and outage (`Unavailable` across all top-bar slots) states | **Pass** |
| **Safety & compatibility** | Ownership isolation, device IDs, target SSRF checks, WS origin checks, Auth gate, disconnect guard, budgets, and docs/build gates pass | Full Python suite (`112 passed, 1 skipped` on env-only `PUSHER_TEST_POSTGRES_DSN`), `test_console.mjs` (`23 passed`), `vite build` + `check_bundle_size.mjs` (`22` chunks, max `230.49 kB`), `verify_docs_integrity.py` (`24` files, `103` clauses, `5` palette tokens), `smoke_operator_console.mjs`, `docker compose config -q`, live `local_app` Chrome Auth check (no offline bypass, zero CSP errors), and `git diff --check` | **Pass** |

---

## Remaining Prerequisites Beyond Part 1

1. **Part 2 — Owner-scoped cloud result storage contract & migrations:** Supabase PostgreSQL schema/RPC/RLS contract for saving completed local-PC test results directly under the signed-in operator's identity (test fixtures in Part 1 intentionally wrote only to isolated disposable SQLite under `PUSHER_APP_DATA_DIR`).
2. **Part 3 — Durable unsaved retry queue & cloud history/comparison UX.**
3. **Part 4 — Signed Windows installer, bundled Python/Node runtime packaging, and clean-machine acceptance testing.**
4. *(When validating containerized staging / PostgreSQL CI parity locally)* Start Docker Desktop or supply `PUSHER_TEST_POSTGRES_DSN` to execute [test_native_postgres.py](../../testing/unit/test_native_postgres.py) and run `caddy validate` in CI/container.
