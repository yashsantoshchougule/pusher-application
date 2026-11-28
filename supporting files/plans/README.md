# Pusher Web Application Plans Index

This directory tracks all architectural and engineering implementation plans for **Pusher Web Application** (`C:\yash\projects\pusher web application`).

## Naming Convention
* Architectural & feature plans: `plan_<topic_description>.md`
* Task / audit remediation plans: `<ID>-<topic>.md`

## Active Plan Index

| Plan Document | Scope & Objective |
| :--- | :--- |
| [`plan_web_application_foundation.md`](./plan_web_application_foundation.md) | Master architectural blueprint transitioning Pusher from single-node local website/app to a Multi-Tenant Cloud Web Application (Supabase PostgreSQL, Container Cgroup RAM & Quota Controls, App-Only Shell, Locked 5-Color Dark UI, and 103-Point Production Readiness). |
| [`plan_multipart_build_roadmap.md`](./plan_multipart_build_roadmap.md) | Dependency-ordered 8-part execution split (`Part 0` through `Part 7`) mapping exact deliverables, governing rules, `103` clauses, and verification gates across backend, database, frontend, and production deployment. |
| [`plan_part1_persistence_and_migrations.md`](./plan_part1_persistence_and_migrations.md) | Part 1 blueprint defining the versioned Supabase PostgreSQL schema (`up`/`down` migrations), `asyncpg` PgBouncer-safe pool, `SELECT ... FOR UPDATE` quota locking, soft deletes, RLS, DLQ, and `local_dev` test fallback. |
| [`plan_part2_control_plane_and_auth.md`](./plan_part2_control_plane_and_auth.md) | Part 2 blueprint covering FastAPI control-plane boot, PyJWT JWKS verification, cgroup container RAM limits, `/healthz` & `/readyz`, redacted JSON logs, and multi-tenant profile/export/deletion APIs. |
| [`plan_part3_target_verification_and_guard.md`](./plan_part3_target_verification_and_guard.md) | Part 3 blueprint covering SSRF IP/port filtering, obfuscated-IP blocking, `PinnedSafeResolver`, 8 KB project name detection, sealed 48h `pusher_guard.py`, atomic `3/24h` quota, and device/host burn enforcement. |
| [`plan_part4_load_engine_and_breakers.md`](./plan_part4_load_engine_and_breakers.md) | Part 4 blueprint covering `crash_diagnosis`, 3 safety circuit breakers, `AiohttpLoadClient`, parameterized API journeys with transient secrets, multi-process worker scaling, `RunManager` dual VU+RAM scheduler, and WebSocket/HTTP control routers. |
| [Application completion plan](./plan_parts_5_7_application_completion.md) | Parts 5–7 reporting, React operator console, and local deployment configuration. |
