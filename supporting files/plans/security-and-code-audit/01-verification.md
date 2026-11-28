# Audit closeout and local verification

The audit found and remediated 15 issues in implemented Parts 0–4. Fourteen were Must Fix and one was Should Fix. Each issue has a saved prompt, implementation evidence, and a local result.

| ID | Finding | Plan | Result |
| --- | --- | --- | --- |
| AUD-01 | Public database grants | [Prompt](AUD-01-database-access.md) | [Resolved](AUD-01-result.md) |
| AUD-02 | Guard state races | [Prompt](AUD-02-guard-state.md) | [Resolved](AUD-02-result.md) |
| AUD-03 | Guard device binding | [Prompt](AUD-03-device-binding.md) | [Resolved](AUD-03-result.md) |
| AUD-04 | JWT provider calls and key expiry | [Prompt](AUD-04-jwks-refresh.md) | [Resolved](AUD-04-result.md) |
| AUD-05 | WebSocket authentication and lifecycle | [Prompt](AUD-05-websocket.md) | [Resolved](AUD-05-result.md) |
| AUD-06 | Probe and dry-run admission | [Prompt](AUD-06-probe-and-dry-run-admission.md) | [Resolved](AUD-06-result.md) |
| AUD-07 | HTTP and journey payload bounds | [Prompt](AUD-07-payload-boundaries.md) | [Resolved](AUD-07-result.md) |
| AUD-08 | Run shutdown and reservations | [Prompt](AUD-08-run-shutdown.md) | [Resolved](AUD-08-result.md) |
| AUD-09 | Breakers and telemetry | [Prompt](AUD-09-breakers-and-telemetry.md) | [Resolved](AUD-09-result.md) |
| AUD-10 | Journey outcome accounting | [Prompt](AUD-10-journey-results.md) | [Resolved](AUD-10-result.md) |
| AUD-11 | Disconnect and polling fallback | [Prompt](AUD-11-disconnect-and-polling.md) | [Resolved](AUD-11-result.md) |
| AUD-12 | Concurrent migration startup | [Prompt](AUD-12-migration-lock.md) | [Resolved](AUD-12-result.md) |
| AUD-13 | Account deletion and export | [Prompt](AUD-13-account-lifecycle.md) | [Resolved](AUD-13-result.md) |
| AUD-14 | Startup validation and logging | [Prompt](AUD-14-startup-and-logging.md) | [Resolved](AUD-14-result.md) |
| AUD-15 | Sandbox scope and probe deadlines | [Prompt](AUD-15-sandbox-and-probe-boundaries.md) | [Resolved](AUD-15-result.md) |

## Backend tests

`.venv\Scripts\python.exe -m pytest "supporting files/testing/unit" -q --basetemp "supporting files/testing/.audit-final-temp"` reported **48 passed, 1 warning**. The warning was the known Starlette TestClient deprecation for its HTTPX adapter. The suite included a real two-worker shutdown exercise against loopback.

## Database verification

`node --test "supporting files/testing/verification/check_database_access.mjs"` reported **1 passed**. The check applied local PostgreSQL migrations, checked effective client-role privileges and application-owner access, exercised rollback, and ran the Guard reservation and conditional write statements.

The verifier used PGlite 0.6.0, installed under `supporting files/testing/.audit-tools`. To restore this dependency locally, use `npm install --prefix "supporting files/testing/.audit-tools" --ignore-scripts --no-package-lock --no-save @electric-sql/pglite@0.6.0`. The application runtime and lockfiles do not depend on it.

## Live application smoke check

The supported `python -m backend.main` entry point started with a disposable SQLite file, `PUSHER_MODE=local_dev`, and an isolated loopback listener. The check passed readiness, offline session, sandbox verification, and a one-step journey. The temporary listener was closed.

## Documentation and dependencies

- `py "supporting files/testing/unit/verify_docs_integrity.py"` passed with 23 documents, 103 clauses, five palette tokens, and valid links.
- `python -m pip_audit --local --progress-spinner off` reported no known vulnerabilities.
- `npm --prefix frontend audit --package-lock-only --audit-level=low` reported 0 vulnerabilities.

## Frontend build

`npm --prefix frontend run build` exited 1 with **Could not resolve entry module "index.html"**. The frontend source tree contains scaffolding. The authenticated React application and frontend unit tests are Part 6 roadmap work, so there were no build chunks or frontend unit tests to measure.

## Remaining release evidence

Parts 5–7 cover reporting, the React console, and deployment. Hosted Supabase policies and credentials, production ingress and WebSocket behavior, high-concurrency calibration, and backup/restore checks remain staging and release gates. Git metadata was absent from this workspace. All audit files and work were kept in the Pusher Web Application folder, with the sibling Pusher folder used as a read-only reference.

The command policy rejected deletion of generated verification directories. The ignored local scratch directories retain synthetic fixtures and installation caches.
