# Pusher Web Application — Walkthroughs Archive

This folder stores verified implementation walkthroughs for each completed build part of **Pusher Web Application**.

| Part | Walkthrough | Scope |
| :--- | :--- | :--- |
| Part 0 | [`part0_foundation_walkthrough.md`](./part0_foundation_walkthrough.md) | Repository guardrails, environment templates, pinned lockfiles (`0` CVEs), and modular package skeletons. |
| Part 1 | [`part1_persistence_walkthrough.md`](./part1_persistence_walkthrough.md) | Versioned PostgreSQL migrations (`up`/`down`), bounded `asyncpg` PgBouncer pool, atomic guard quota locking, soft deletes, and DLQ. |
| Part 2 | [`part2_control_plane_walkthrough.md`](./part2_control_plane_walkthrough.md) | FastAPI control-plane boot, PyJWT JWKS verification, cgroup host RAM clamping, `/healthz` & `/readyz`, redacted JSON logs, and profile export/deletion. |
| Part 3 | [`part3_target_verification_walkthrough.md`](./part3_target_verification_walkthrough.md) | SSRF blocklist, `{80, 443, 8080, 8443}` port whitelist, obfuscated IP blocks, `PinnedSafeResolver`, 8 KB probe, and sealed 48h `pusher_guard.py`. |
| Part 4 | [`part4_load_engine_walkthrough.md`](./part4_load_engine_walkthrough.md) | 6 traffic profiles, 3 safety circuit breakers, 4 KB/10 MB/512 B HTTP runner, multi-step API journeys, `RunManager` dual VU+RAM quotas, `<200ms` stop, 15s disconnect guard, and WebSocket auth/origin checks. |
| Parts 5–7 | [Application completion walkthrough](./parts5_7_application_completion.md) | Run reports, authenticated console, deployment configuration, and local verification. |
