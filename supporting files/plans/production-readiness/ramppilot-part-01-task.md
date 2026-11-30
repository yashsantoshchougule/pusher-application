# RampPilot Part 1 Task — Explicit PC-Based Local Runtime

## Goal

> Implement and verify Part 1 of RampPilot's PC-based runtime. Prove that the installed-app launch path, load engine, workers, dry runs, status, telemetry, Stop, and RAM measurements run on the operator's laptop or PC, with no automatic fallback to a hosted load engine. Preserve the path for Supabase sign-in and owner-scoped cloud database storage of completed results. Finish Part 1 only after its acceptance checks pass. Then stop and report the evidence.

Specification reference: [RampPilot local runtime requirements](ramppilot-local-runtime.md).

Scope boundary: this task covers **Part 1 only**. Operator-scoped cloud result storage contracts/migrations (Part 2), durable unsaved retry/history (Part 3), and Windows installer/clean-machine packaging (Part 4) stay separate.

---

## Verified Current Behavior vs. Hypotheses

### Verified Facts (Observed in Files & Baseline Reproduction)

1. **Launcher & `DATABASE_URL` inference:**
   - [Launch Pusher.cmd](../../../Launch%20Pusher.cmd) invokes [launch-app.vbs](../../../frontend/scripts/launch-app.vbs), which executes `node "frontend\scripts\dev-full.mjs" --auto --app --wait-window --log`.
   - In [dev-full.mjs](../../../frontend/scripts/dev-full.mjs#L26-L33), `--auto` reads `.env` and flips `offline = !/^postgres(ql)?:\/\//i.test(dbVal)`. Because checkout `.env` has `DATABASE_URL` set, `--auto` launches in `PUSHER_REQUIRE_POSTGRES=true` mode rather than an explicit deterministic PC runtime mode.
   - `dev-full.mjs` always launches **two** processes (`python -m backend.main` on `127.0.0.1:8000` and `vite` dev server on `127.0.0.1:3000` proxying `/api`, `/healthz`, `/readyz`), stores Chrome `--user-data-dir` and `launcher.log` inside `frontend/.pusher-app-profile/` instead of the user's application-data directory, and uses asynchronous `spawn('taskkill', ...)` in `stop()` so child processes can survive launcher exit.
   - `checkConsoleReady()` checks only `/healthz` (`200`) and `/pusher.webmanifest` (`display === 'standalone'`), without confirming runtime mode or execution location.
2. **Backend mode & routes (`127.0.0.1:8000` / `:3000` observed):**
   - Baseline loopback probe confirmed PID `32344` (`python.exe -m backend.main` on `127.0.0.1:8000`) returned `/healthz -> {"status":"alive","mode":"local_dev"}`, `/readyz -> {"status":"ready","database":"postgresql"}`, and `/api/session -> HTTP 401` (because checkout `.env` configures Supabase + Postgres with `PUSHER_OFFLINE_DEV=false`). PID `38716` (`node.exe vite.js` on `127.0.0.1:3000`) proxied `/healthz` and `/readyz` to port `8000`.
   - [backend/main.py](../../../backend/main.py#L323-L330) does not serve compiled `frontend/dist/` assets; `/` returns JSON service metadata.
   - [backend/core/config.py](../../../backend/core/config.py#L158-L160) only accepts `PUSHER_MODE` in `{"local_dev", "production"}`. Signed-in local PC execution has no dedicated mode distinct from `local_dev` developer sandbox and `production` hosted server.
3. **Vite proxy target risk:**
   - [vite.config.js](../../../frontend/vite.config.js#L4) accepts `PUSHER_DEV_API_ORIGIN` verbatim with zero loopback validation. A developer env variable pointing to a remote URL would proxy `/api/load/*`, `/api/system/*`, and `/api/journey/dry-run` off-PC.
4. **Frontend outage & launch gating gaps:**
   - In [runMonitor.js](../../../frontend/src/lib/runMonitor.js#L82-L90), failed WebSocket reconnects execute `onConnection('Polling')` inside `current.onclose` even when the socket never opened and the backend is unreachable, flickering between `'Reconnecting'` and `'Polling'` every `2s`.
   - [DashboardView.jsx](../../../frontend/src/pages/workspace/DashboardView.jsx#L125), [TrafficView.jsx](../../../frontend/src/pages/workspace/TrafficView.jsx#L274), and [JourneyView.jsx](../../../frontend/src/pages/workspace/JourneyView.jsx#L24) do not disable `Start load test now`, `Save & launch`, or `Dry run steps once` when the local backend is unreachable.
   - [operatorApi.js](../../../frontend/src/lib/operatorApi.js#L16-L34) throws generic `TypeError: Failed to fetch` on stopped single-origin backend instead of surfacing a typed local-engine-unavailable error distinct from cloud auth or result-save failures.
5. **Memory labeling & service-loss staleness:**
   - [system_limits.py](../../../backend/core/system_limits.py#L68-L88) labels non-container hosts `"scope": "server"` rather than `"pc"` in local runtime.
   - [WorkspaceMemory.jsx](../../../frontend/src/components/WorkspaceMemory.jsx#L38-L58) renders `"Server RAM used"` / `"Server RAM free"` instead of `"PC RAM used"` / `"PC RAM available"` with a `"This PC"` indicator, polls `/api/system/memory` every `15s` only, and retains stale `used_mb`/`available_mb` values after `connection` drops to `'Reconnecting'`.
   - [TrafficView.jsx](../../../frontend/src/pages/workspace/TrafficView.jsx#L155) and [DashboardView.jsx](../../../frontend/src/pages/workspace/DashboardView.jsx#L66-L105) omit `"This PC"` source framing and do not clearly separate OS `PC RAM available` from `Safe test budget`.
6. **Baseline verification observations (prior to any edits):**
   - Two orphaned smoke processes from an earlier run (`PID 33600` on `127.0.0.1:31682` and `PID 20672` on `127.0.0.1:31683`) occupied the hardcoded default ports in [smoke_operator_console.mjs](../../../supporting%20files/testing/verification/smoke_operator_console.mjs#L9-L10), causing an unconfigured default smoke run to fail with `Port 31682 is already in use`. Re-running with `PUSHER_DEV_FRONTEND_PORT=34182` and `PUSHER_DEV_BACKEND_PORT=34183` passed (`Local console smoke passed: 3 steps, 1927 sandbox requests, 5 samples, JSON and PDF.`).
   - [check_proxy_outage.mjs](../../../supporting%20files/testing/verification/check_proxy_outage.mjs) passed.
   - Python unit suite passed `87 passed, 1 skipped` (`test_native_postgres.py` skipped when `PUSHER_TEST_POSTGRES_DSN` is unset).
   - Frontend [test_console.mjs](../../../supporting%20files/testing/unit/test_console.mjs) passed `17/17`; `vite build` built in `6.29s`; `check_bundle_size.mjs` verified `22` JS chunks (max `230.49 kB`); `verify_docs_integrity.py` passed (`24` files, `103` clauses).
   - [README.md](../../../README.md) contains trailing UTF-16LE null bytes causing binary-file read errors in text tools.

### Hypotheses (To Confirm During Execution & Verification)

- Serving compiled `frontend/dist/` directly from FastAPI on `127.0.0.1:<port>` with the exact CSP rule matching `Caddyfile` (`default-src 'self'; connect-src 'self' ws://127.0.0.1:<port> ws://localhost:<port> <SUPABASE_URL> ...`) will load React + Supabase Auth + WebSockets cleanly with zero console CSP violations.
- Synchronous `spawnSync('taskkill', ['/PID', ..., '/T', '/F'])` on launcher shutdown will prevent surviving Python/uvicorn child listeners on Windows.

---

## Affected Files & Callers Inventory

### Launchers, Proxy & Deployment Markers

| File | Role & Callers |
| --- | --- |
| [Launch Pusher.cmd](../../../Launch%20Pusher.cmd) | Desktop Windows batch entrypoint launching `launch-app.vbs`. |
| [launch-app.vbs](../../../frontend/scripts/launch-app.vbs) | Runs `node frontend/scripts/dev-full.mjs` with `--local` (replacing `--auto`). |
| [dev-full.mjs](../../../frontend/scripts/dev-full.mjs) | Explicit `--local` (single-origin bundled FastAPI + app-data dir), `--offline`, and `--dev` orchestration + clean shutdown. Called by shortcut and [smoke_operator_console.mjs](../../../supporting%20files/testing/verification/smoke_operator_console.mjs). |
| [frontend/package.json](../../../frontend/package.json) | Declares `dev`, `dev:full`, `app:local`, `build`, `preview`. |
| [frontend/vite.config.js](../../../frontend/vite.config.js) | Dev server proxy for `/api`, `/healthz`, `/readyz`; enforces loopback-only `PUSHER_DEV_API_ORIGIN`. |
| [compose.yaml](../../../compose.yaml), [compose.split.yaml](../../../compose.split.yaml), [Caddyfile](../../../Caddyfile) | Hosted/container verification configuration; documented explicitly as non-local-PC hosted verification only. |

### Backend Control Plane, Engine & Resource Reporting

| File | Role & Callers |
| --- | --- |
| [config.py](../../../backend/core/config.py) | Adds `PUSHER_MODE=local_app`, `execution_location`, `serve_ui`, per-user app-data paths, strict loopback/origin/no-offline guards, and non-inference from `DATABASE_URL`. |
| [main.py](../../../backend/main.py) | Serves compiled `frontend/dist/` on same loopback origin when `local_app` / `serve_ui`, keeps API CSP strict (`default-src 'none'`), updates `/healthz` and `/readyz` runtime markers. |
| [auth_deps.py](../../../backend/api/auth_deps.py) | Enforces verified JWTs in `local_app` (never permitting `offline_connection` or `offline:operator`). |
| [target_policy.py](../../../backend/core/target_policy.py), [target_service.py](../../../backend/core/target_service.py) | Preserves SSRF blocklist + 48h Guard + device lock for `local_app` (`requires_signed_operator`), keeps built-in sandbox fixture allowed outside `production`. |
| [target_router.py](../../../backend/api/target_router.py), [load_router.py](../../../backend/api/load_router.py), [journey_router.py](../../../backend/api/journey_router.py) | Allows sandbox fixture outside `production`, keeps WS origin validation strict, routes Start/DryRun/Status/Stop/WS locally. |
| [system_limits.py](../../../backend/core/system_limits.py), [system_router.py](../../../backend/api/system_router.py) | Reports `"scope": "pc"`, `"source_label": "This PC"`, `"execution_location"`, and coordinator PID (when non-production authenticated) without breaking `server`/`container` unit contracts. |
| [load_engine.py](../../../backend/core/load_engine.py), [run_manager.py](../../../backend/core/run_manager.py) | Exposes `execution_location`, `coordinator_pid`, `worker_pids`, `worker_mode` on non-production telemetry snapshots while preserving RSS vs `estimated` accuracy and quotas. |

### Frontend Console & State Flow

| File | Role & Callers |
| --- | --- |
| [operatorApi.js](../../../frontend/src/lib/operatorApi.js) | Enforces relative same-origin API paths (blocks accidental external base URLs) and tags network/`503 backend_unavailable` errors as `local_engine_unavailable`. |
| [runMonitor.js](../../../frontend/src/lib/runMonitor.js) | Stops `'Polling'` flicker on closed failed WebSocket retries; transitions cleanly to `'Unavailable'` until backend recovers. |
| [consoleState.js](../../../frontend/src/lib/consoleState.js) | Adds `engineReady(connection)` and `isLocalPc(memory, capacity)` helpers. |
| [App.jsx](../../../frontend/src/App.jsx), [AuthPage.jsx](../../../frontend/src/pages/AuthPage.jsx) | Distinguishes unreachable local engine errors on `/api/session` from Supabase account errors cleanly. |
| [Workspace.jsx](../../../frontend/src/pages/Workspace.jsx) | Tracks `engineAvailable`, disables/blocks `start()` if local service unreachable, keeps sidebar status accurate, updates error banner cleanly. |
| [WorkspaceMemory.jsx](../../../frontend/src/components/WorkspaceMemory.jsx) | Renders **This PC**, **Test RAM** (`est.` on estimated vs unlabelled RSS on multiprocess, `0 MB` when idle/stopped), **PC RAM used**, and **PC RAM available**; immediately clears stale values to `Unavailable` on outage and resamples on reconnect. |
| [DashboardView.jsx](../../../frontend/src/pages/workspace/DashboardView.jsx), [TrafficView.jsx](../../../frontend/src/pages/workspace/TrafficView.jsx), [JourneyView.jsx](../../../frontend/src/pages/workspace/JourneyView.jsx) | Disable Start / Save & launch / Dry run when `!engineAvailable`, show clear non-fallback notice, display **This PC** capacity source, and separate actual **PC RAM available** from **Safe test budget**. |

### Documentation & Tests

| File | Role & Callers |
| --- | --- |
| [README.md](../../../README.md), [architecture_and_standards.md](../../rules/architecture_and_standards.md), [memory_management.md](../../rules/memory_management.md) | Fix `README.md` encoding and document explicit PC runtime (`local_app`), dev sandbox (`local_dev`), and hosted staging topology cleanly. |
| [test_console.mjs](../../testing/unit/test_console.mjs), [test_operations.py](../../testing/unit/test_operations.py) | Add unit tests for `watchRun` unavailability, `engineReady`, `local_app` config guards, `"pc"` scope, and `execution_location`. |
| New regression tests under `supporting files/testing/` | End-to-end loopback `local_app` process + worker PID + RSS/est. + unavailability + no-fallback tests. |

---

## Expected Behavior & Design Decisions

1. **Three Explicit Runtime Modes (`local_dev`, `local_app`, `production`):**
   - `local_app`: Activated explicitly via `--local` / `Launch Pusher.cmd`. Always binds loopback (`127.0.0.1` / `localhost` / `::1`), serves compiled `frontend/dist/` + API + WS from one loopback origin, refuses `PUSHER_OFFLINE_DEV=true` and `PUSHER_REQUIRE_POSTGRES=true`, ignores `.env` `DATABASE_URL` / `SUPABASE_SECRET_KEY`, stores per-user runtime artifacts/browser profile/fixture DB inside OS `%LOCALAPPDATA%\RampPilot` (or `PUSHER_APP_DATA_DIR`), and reports `execution_location = "local_pc"`.
   - `local_dev`: Preserved for `--offline` / `--dev` developer testing (`smoke_operator_console.mjs`, Vite proxy).
   - `production`: Preserved for hosted Compose/Caddy verification and staging CI checks; clearly documented as hosted verification outside RampPilot's PC runtime path.
2. **Zero Fallback on Outage:**
   - Vite dev proxy (`vite.config.js`), `operatorApi.js`, `runMonitor.js`, `Workspace.jsx`, and launcher scripts all reject non-loopback API targets and surface explicit local-engine unavailability states with zero redirection to hosted servers.
3. **Accurate Resource Reporting (`This PC`):**
   - Top bar (`WorkspaceMemory.jsx`) shows **This PC** source context alongside **Test RAM**, **PC RAM used**, and **PC RAM available**, separating **PC RAM available** (OS free memory) cleanly from **Safe test budget** in Traffic Setup and Dashboard.
   - Multiprocess active runs show measured worker RSS (`worker_rss`, no `est.`), shared-process runs show estimated RAM (`estimated`, keeping `est.`), idle/stopped runs reset **Test RAM** to `0 MB`, and backend loss displays **Unavailable** cleanly across all three counters.

---

## Ordered Implementation Steps

1. Update [config.py](../../../backend/core/config.py) with `local_app`, `execution_location`, per-user app-data paths, non-inference from `DATABASE_URL`, and loopback/offline/postgres runtime guards.
2. Update [system_limits.py](../../../backend/core/system_limits.py), [system_router.py](../../../backend/api/system_router.py), and [load_engine.py](../../../backend/core/load_engine.py) for `pc` scope, `source_label`, `execution_location`, `coordinator_pid`, and `worker_pids`.
3. Update [main.py](../../../backend/main.py), [target_policy.py](../../../backend/core/target_policy.py), [target_service.py](../../../backend/core/target_service.py), [target_router.py](../../../backend/api/target_router.py), [load_router.py](../../../backend/api/load_router.py), and [journey_router.py](../../../backend/api/journey_router.py) to serve `frontend/dist/` on single loopback origin in `local_app` with strict CSP + local execution enforcement while keeping `production` sandbox-locked.
4. Update [vite.config.js](../../../frontend/vite.config.js), [dev-full.mjs](../../../frontend/scripts/dev-full.mjs), [launch-app.vbs](../../../frontend/scripts/launch-app.vbs), and [frontend/package.json](../../../frontend/package.json) for `--local`, instance verification/reuse, synchronous child tree shutdown, app-data dir, and loopback-only `PUSHER_DEV_API_ORIGIN`.
5. Update [operatorApi.js](../../../frontend/src/lib/operatorApi.js), [runMonitor.js](../../../frontend/src/lib/runMonitor.js), [consoleState.js](../../../frontend/src/lib/consoleState.js), [App.jsx](../../../frontend/src/App.jsx), [Workspace.jsx](../../../frontend/src/pages/Workspace.jsx), [WorkspaceMemory.jsx](../../../frontend/src/components/WorkspaceMemory.jsx), [DashboardView.jsx](../../../frontend/src/pages/workspace/DashboardView.jsx), [TrafficView.jsx](../../../frontend/src/pages/workspace/TrafficView.jsx), [JourneyView.jsx](../../../frontend/src/pages/workspace/JourneyView.jsx), and [index.css](../../../frontend/src/index.css) (styling only if needed inside the locked 5-color system).
6. Clarify hosted-verification markers in [compose.yaml](../../../compose.yaml), [compose.split.yaml](../../../compose.split.yaml), and [Caddyfile](../../../Caddyfile); fix [README.md](../../../README.md) UTF-8 encoding and update runtime docs ([architecture_and_standards.md](../../rules/architecture_and_standards.md), [memory_management.md](../../rules/memory_management.md)).
7. Add/update unit and end-to-end tests under `supporting files/testing/` covering every Part 1 gate criteria.
8. Run all verification commands, inspect `git diff --check`, audit file-by-file, and write `supporting files/plans/production-readiness/ramppilot-part-01-result.md`.

---

## Compatibility Risks & Mitigations

- **CSP blocking bundled React/Supabase in FastAPI SPA mode:** Validate live Chrome load of compiled `frontend/dist` served directly by FastAPI with zero CSP console errors; mirror `Caddyfile` headers cleanly while keeping `/api/*` at `default-src 'none'`.
- **Checkout `.env` `DATABASE_URL` interfering with `local_app`:** Clear `DATABASE_URL`/`SUPABASE_SECRET_KEY` in `--local` subprocess env AND ignore `DATABASE_URL` inside `Settings.uses_postgres` when `pusher_mode == "local_app"`.
- **Existing tests (`test_operations.py`, `test_part2`, `test_part4`, `smoke_operator_console.mjs`, `check_proxy_outage.mjs`):** Keep `server_memory_snapshot()` default `"server"`/`"container"` behavior for `local_dev`/`production`, preserve `local_dev --offline` Vite flow for smoke/proxy scripts, and keep `PUSHER_MODE="prod"` error containing `"PUSHER_MODE"`.
- **Orphaned listeners on Windows:** Use synchronous `spawnSync('taskkill', ['/PID', ..., '/T', '/F'])` in `dev-full.mjs` `stop()`.

---

## Verification Commands & Expected Results

1. `.\.venv\Scripts\python.exe "supporting files/testing/unit/verify_docs_integrity.py"` -> exit `0` (`VERIFIED OK`, valid links, 103 clauses, 5 palette tokens).
2. `.\.venv\Scripts\python.exe -m pytest "supporting files/testing/unit" -q` -> all non-PG tests pass (`test_native_postgres.py` noted separately if `PUSHER_TEST_POSTGRES_DSN` is unset; verify with Docker Postgres if available).
3. `node --test "supporting files/testing/unit/test_console.mjs"` -> exit `0`, all cases pass.
4. `npm --prefix frontend run build` + `node "supporting files/testing/verification/check_bundle_size.mjs"` -> exit `0`, zero chunks `>= 500 kB`, 5 palette colors present.
5. `node "supporting files/testing/verification/check_proxy_outage.mjs"` -> exit `0`, `503 backend_unavailable`, recovery `200`, genuine `500` preserved.
6. Local app end-to-end runtime verification (`--local` listener PID on `127.0.0.1`, synthesized `DATABASE_URL` non-inference check, worker PIDs + RSS/estimated + Stop + outage gating + no cloud fallback) -> passes cleanly with process & network evidence.
7. `node "supporting files/testing/verification/smoke_operator_console.mjs"` on free loopback ports -> passes cleanly with zero orphaned listeners afterward.
8. `git diff --check` -> exit `0`.

---

## Blocking Conditions

Completion of Part 1 is blocked if any of the following cannot pass on this machine:
- Bundled UI served from local FastAPI fails CSP or Supabase Auth client boot or OAuth/session callback checks on loopback.
- Multi-process worker spawn on Windows fails to report live OS `worker_pids` / `worker_rss` telemetry or fails `< 200 ms` Stop cleanup.
- Any request path during local engine outage falls back to a non-loopback/hosted endpoint instead of failing locally and disabling Start.
- Required test suites fail or cannot be run safely without leaving orphaned listeners or modified user secrets.
