# RampPilot local runtime requirements

## Required behavior

Run the RampPilot interface, local application service, load engine, worker processes, and live telemetry on each operator's own laptop or PC. Use Supabase Auth for sign-in and the cloud database for saved test results and the associated operator records. The load test's CPU, RAM, and network traffic come from the user's PC. The cloud uses its ordinary resources for account and database operations. A remote application under test still receives the operator's authorized requests and handles them using its own resources.

## What the current project already does

| Area | Current behavior | What remains |
| --- | --- | --- |
| Local execution | The development launcher starts FastAPI and the frontend on loopback. The local FastAPI process runs the load engine and reports its own machine's RAM. Explicit offline mode uses SQLite for the development sandbox. [Local launcher](../../../frontend/scripts/dev-full.mjs) | Keep local execution and use cloud Auth and database persistence for the supported product. |
| Windows shortcut | The shortcut runs the launcher with `--auto`. A PostgreSQL URL in the checkout can select online mode. The load engine continues to run locally in that mode. [Shortcut](../../../frontend/scripts/launch-app.vbs) | Package a deterministic local launcher that uses operator sign-in and ships without a shared database password. |
| Hosted runtime | Compose starts the engine on the backend host in production mode. Caddy sends traffic configuration, load control, telemetry, and RAM requests to that backend. [Compose](../../../compose.yaml) · [Caddy routing](../../../Caddyfile) | Exclude the hosted engine from the local product release path. |
| Database access | The current deployment grants FastAPI's database owner role access to application tables and denies browser roles direct access. [Database permissions migration](../../../migrations/versions/002_backend_only_data_access.up.sql) | Provide authenticated, owner-scoped database operations before distributing the local runner. |

## Code and delivery changes required

1. **Launch and package the local app.** Update the Windows shortcut and launcher so they start the bundled UI and local service on the user's PC every time. Serve compiled assets and the local API through one loopback origin. Package dependencies and store per-user runtime settings in the application-data directory. Make a second window reuse the intended local instance and verify clean shutdown.
2. **Keep Supabase sign-in.** In `backend/core/config.py`, `backend/main.py`, and the auth dependencies, distinguish the signed-in local runtime from the developer sandbox. Use Supabase sign-in and verify the operator identity locally. Require loopback binding and same-origin access for the local service. Keep Start unavailable if the local engine is unreachable. Review packaged-app callback addresses for registration, OAuth, and recovery.
3. **Reuse the existing load engine and safety checks.** Keep target ownership verification, target restrictions, RAM and socket limits, circuit breakers, and Emergency Stop in force. Use that same local engine for authorized dry runs, live tests, and telemetry. Keep the built-in sandbox available as a local test fixture. Treat the test target as an explicitly authorized destination.
4. **Label and measure the user's device.** In `WorkspaceMemory.jsx`, the system memory endpoint, and the Traffic Setup and Dashboard capacity summaries, identify the source as **This PC** for the installed local runtime. Show **Test RAM**, **PC RAM used**, and **PC RAM available**. A multiprocess run has measured worker RSS. A shared-process run has an estimate and should keep its `est.` label. Display an unavailable state if the local service stops reporting. Keep the PC's available memory distinct from the safe test budget.
5. **Save finished runs to the cloud database.** Replace the installed app's owner-level PostgreSQL connection with narrowly scoped, authenticated database operations. Derive record ownership from the verified operator identity and preserve the existing default of denying direct access to application tables. Ship only client-safe configuration and per-user authentication. Store the run ID, approved settings, result metrics, and report data. Keep raw credentials and target query secrets out of uploads. Use the run ID to make retries idempotent. If saving fails, mark the result as unsaved or awaiting retry and keep its local copy until the database confirms it was saved. Keep live telemetry and PDF generation local.
6. **Align release documentation and checks.** Update the memory rules, architecture guide, and rollout checklist for local execution with cloud account and database services. Verify each supported hardware configuration before claiming a test capacity.

## Acceptance checks

- Install and launch on a clean Windows PC. Sign in through Supabase and verify that the engine, workers, telemetry, and RAM readings originate on that PC. Process and network traces should show cloud account and database traffic alongside the requests from the PC to the authorized target.
- Verify used and available RAM against OS measurements. Confirm that **Test RAM** returns to idle after Stop and that local admission respects the existing device budget.
- Finish a small test against an authorized fixture. Confirm the completed run is saved once in the database, history loads after restart, and a second account cannot read or change that run.
- Simulate a database outage after sign-in. Confirm the UI distinguishes completed from saved, retains the unsaved result, and accepts one retry without creating a duplicate.
- Verify the app handles an unreachable local engine without sending the test to a hosted server. Exercise target ownership, Emergency Stop, disconnect behavior and PDF and JSON exports.

This document records the architecture requirement and implementation gaps. Application code and runtime settings were outside the scope of this review.
