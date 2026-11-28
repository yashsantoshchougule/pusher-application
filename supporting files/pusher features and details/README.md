# Pusher Web Application — Features & Technical Specifications Index

This folder stores modular Markdown feature specifications for **Pusher Web Application** (`C:\yash\projects\pusher web application`). Add new `NN_<feature_name>.md` files here as new web-application capabilities are planned and verified.

## Governed By
* [Operational Directive & 5-Color Design System](../rules/operational_directive_research_and_verification.md)
* [System Architecture & Web App Standards](../rules/architecture_and_standards.md)
* [103-Point Production Readiness Clauses](../rules/production_readiness_103_clauses.md)

## Core Feature Catalog

| Spec File | Subsystem & Capabilities |
| :--- | :--- |
| [01 — Auth, Profile & Multi-Tenant Isolation](./01_auth_profile_and_multi_tenant_isolation.md) | Supabase JWT/JWKS auth, Google/GitHub/Email OAuth, `/auth/recovery`, `/terms` consent, Operator Profile (`>= 51 MB` RAM defaults), per-`user_id` isolation, `X-Pusher-Device-ID` binding. |
| [02 — Target Verification, SSRF & Pusher Guard](./02_target_verification_ssrf_and_pusher_guard.md) | Live URL + DNS checks, Auto-Detect Project Name (`8 KB` stream), SSRF IP/port blocklist, `PinnedSafeResolver`, 48h `pusher_guard.py` Lockbox (`3/day` limit, SHA-256, Burn Registry), `local_dev` Sandbox toggle. |
| [03 — Load Engine Scaling & Traffic Modes](./03_load_engine_scaling_and_traffic_modes.md) | Multi-process `WorkerRunner`, `AiohttpLoadClient` + `uvloop`/`winloop`, `4 KB` chunk discard (`10 MB` cap), Step-Ramp / Sudden Rush / Steady Crowd, Cache-Buster, Multi-Step API Journey & Dry Run, `RunManager` concurrency & container RAM quotas. |
| [04 — Safety Circuit Breakers & Emergency Stop](./04_safety_circuit_breakers_and_emergency_stop.md) | 5xx Crash Breaker, High-VU connection calibration, 429/403 WAF Breaker, Latency/Timeout Breaker, Host Loop-Lag Guard, 15s Client Disconnect Guard, `< 200ms` Emergency Stop, CDN Cache Detector. |
| [05 — Telemetry, Crash Diagnosis, Reports & PDF Export](./05_telemetry_crash_diagnosis_reports_and_pdf.md) | 1s WebSocket + HTTP fallback, O(1) rolling histograms, Unified `ProjectHealthChart`, Per-Endpoint Crash & Failure Point Diagnosis, Cursor-paginated History (`< 25 KB`), Run Cloning & Comparison, Vector ReportLab PDF Export. |
