# Load Engine, Telemetry & Reports Remediation — Master Issue Report (Section 2.B)

**Source:** Repository Deep Audit Section `2.B` (`What Looks Completely Done, But Is Partially Done — Load Engine, Telemetry & Reports Subtle Bugs`)  
**Governing Rules:** [`operational_directive_research_and_verification.md`](../../rules/operational_directive_research_and_verification.md), [`memory_management.md`](../../rules/memory_management.md), [`safety_limits.md`](../../rules/safety_limits.md), [`production_readiness_103_clauses.md`](../../rules/production_readiness_103_clauses.md), [`enforcing-pusher-webapp-rules`](../../../.agents/skills/enforcing-pusher-webapp-rules/SKILL.md)  
**Feature Specs:** [`03_load_engine_scaling_and_traffic_modes.md`](../../pusher%20features%20and%20details/03_load_engine_scaling_and_traffic_modes.md), [`04_safety_circuit_breakers_and_emergency_stop.md`](../../pusher%20features%20and%20details/04_safety_circuit_breakers_and_emergency_stop.md), [`05_telemetry_crash_diagnosis_reports_and_pdf.md`](../../pusher%20features%20and%20details/05_telemetry_crash_diagnosis_reports_and_pdf.md)  
**Storage Mode:** All plans, prompts, tests, and individual verification reports are stored locally inside `supporting files/` (nothing stored in external cloud Drive).

---

## Execution Order & Tracking Table

Issues are resolved strictly **one at a time**, `Must Fix` items first in source order, followed by `Should Fix`:

| Order | Issue ID | Priority | Exact Issue Title | Plan & Detailed Prompt | Verification Report | Target Status |
| :---: | :--- | :--- | :--- | :--- | :--- | :--- |
| **1** | `SEC-2B-01` | Must Fix | Single-Process `browser_simulation` RAM Under-Estimation (`load_engine.py:442-446`) | [`SEC-2B-01-single-process-browser-ram.md`](./SEC-2B-01-single-process-browser-ram.md) | [`SEC-2B-01-result.md`](./SEC-2B-01-result.md) | Resolved |
| **2** | `SEC-2B-02` | Must Fix | Post-Run Cache Drops Chart Timeline (`run_manager.py:67`) | [`SEC-2B-02-post-run-cache-timeline.md`](./SEC-2B-02-post-run-cache-timeline.md) | [`SEC-2B-02-result.md`](./SEC-2B-02-result.md) | Resolved |
| **3** | `SEC-2B-03` | Must Fix | `crash_diagnosis.py` & `report_service.py` Gaps | [`SEC-2B-03-crash-diagnosis-and-report-projection.md`](./SEC-2B-03-crash-diagnosis-and-report-projection.md) | [`SEC-2B-03-result.md`](./SEC-2B-03-result.md) | Resolved |
| **4** | `SEC-2B-04` | Must Fix | Vector PDF vs Live Chart Divergence | [`SEC-2B-04-vector-pdf-chart-parity.md`](./SEC-2B-04-vector-pdf-chart-parity.md) | [`SEC-2B-04-result.md`](./SEC-2B-04-result.md) | Resolved |
| **5** | `SEC-2B-05` | Must Fix | DLQ Is Write-Only & Leaks Query String (`load_engine.py:810-833`) | [`SEC-2B-05-dlq-replay-and-query-redaction.md`](./SEC-2B-05-dlq-replay-and-query-redaction.md) | [`SEC-2B-05-result.md`](./SEC-2B-05-result.md) | Resolved |
| **6** | `SEC-2B-06` | Should Fix | Backend `traffic_schedule` & Worker Stagger Divergence | [`SEC-2B-06-traffic-schedule-and-worker-stagger.md`](./SEC-2B-06-traffic-schedule-and-worker-stagger.md) | [`SEC-2B-06-result.md`](./SEC-2B-06-result.md) | Resolved |

---

## Reconciliation & Verification Summary (All 6 Issues Resolved Locally)

- `SEC-2B-01`–`SEC-2B-06` remediation plans (`SEC-2B-*.md`), result reports (`SEC-2B-*-result.md`), and tests are stored locally under `supporting files/`.
- Final verification gate run after all code & test edits:
  - `.venv\Scripts\python.exe -m pytest "supporting files/testing/unit" -q` → `82 passed, 1 warning in 32.82s`
  - `node --test "supporting files/testing/unit/test_console.mjs"` → `17 passed, 0 failed`
  - `npm --prefix frontend run build` → `1542 modules transformed`, built in `7.49s`
  - `node "supporting files/testing/verification/check_bundle_size.mjs"` → `Verified 21 JavaScript chunks. Largest: 230.49 kB. All palette values present.`
  - Note on remaining hosted scope: multi-process/live-PostgreSQL DLQ end-to-end validation requires hosted Supabase credentials documented in [`deployment-and-recovery.md`](../../verification/deployment-and-recovery.md).

---

## Global Invariants Preserved Across Every Issue

1. `local_dev` offline developer mode (`PUSHER_MODE=local_dev`, loopback `PUSHER_OFFLINE_DEV=true`) remains operational while strictly isolated from `production`.
2. Production PostgreSQL stays isolated from SQLite, multi-tenant `user_id` scoping holds on every read/write/WS stream, and target query strings/secrets stay strictly in volatile process RAM (never persisted into `test_runs` or `failed_persistence_dlq`).
3. Memory/transport limits (`4 KB` chunk discard, `10 MB` cap, `512 B` error preview, `51 MB` RAM floor, `0.20 MB/VU` standard vs `0.35 MB/VU` browser-weight), locked 5-color UI/PDF palette (`#011425`, `#242424`, `#1F4959`, `#5C7C89`, `#FFFFFF`), Vite chunk cap `< 500 kB`, and `verify_docs_integrity.py` stay green after every step.
