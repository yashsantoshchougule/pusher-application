# Security, Auth & Database Remediation — Master Issue Report (Section 2.A)

**Source:** Repository Deep Audit Section `2.A` (`What Looks Completely Done, But Is Partially Done — Security, Auth & Database Gaps`)  
**Governing Rules:** [`operational_directive_research_and_verification.md`](../../rules/operational_directive_research_and_verification.md), [`production_readiness_103_clauses.md`](../../rules/production_readiness_103_clauses.md) (`#48`, `#50`, `#51`, `#57`, `#58`, `#84`), [`enforcing-pusher-webapp-rules`](../../../.agents/skills/enforcing-pusher-webapp-rules/SKILL.md)  
**Storage Mode:** All plans, prompts, tests, and individual verification reports are stored locally inside `supporting files/` (nothing stored in external cloud Drive).

---

## Execution Order & Tracking Table

Issues are resolved strictly **one at a time**, `Must Fix` items first in source order, followed by `Should Fix`:

| Order | Issue ID | Priority | Exact Issue Title | Plan & Detailed Prompt | Verification Report | Target Status |
| :---: | :--- | :--- | :--- | :--- | :--- | :--- |
| **1** | `SEC-2A-01` | Must Fix | MFA / 2FA (`Clause #58`) is Client-Only & Incomplete | [`SEC-2A-01-mfa-enforcement-and-management.md`](./SEC-2A-01-mfa-enforcement-and-management.md) | [`SEC-2A-01-result.md`](./SEC-2A-01-result.md) | Resolved |
| **2** | `SEC-2A-02` | Must Fix | OAuth Scopes, Config & Consent (`Clause #57`) | [`SEC-2A-02-oauth-scopes-config-and-consent.md`](./SEC-2A-02-oauth-scopes-config-and-consent.md) | [`SEC-2A-02-result.md`](./SEC-2A-02-result.md) | Resolved |
| **3** | `SEC-2A-03` | Must Fix | `production` Config Startup Check Allows Missing Admin/Auth Keys | [`SEC-2A-03-prod-supabase-key-validation.md`](./SEC-2A-03-prod-supabase-key-validation.md) | [`SEC-2A-03-result.md`](./SEC-2A-03-result.md) | Resolved |
| **4** | `SEC-2A-04` | Must Fix | Dead / Divergent Auth Routes & Weak Profile Validation (`Clause #48`) | [`SEC-2A-04-auth-route-parity-and-profile-validation.md`](./SEC-2A-04-auth-route-parity-and-profile-validation.md) | [`SEC-2A-04-result.md`](./SEC-2A-04-result.md) | Resolved |
| **5** | `SEC-2A-05` | Must Fix | Asyncpg + `?sslmode=verify-full` Pool Trap | [`SEC-2A-05-asyncpg-ssl-verify-full.md`](./SEC-2A-05-asyncpg-ssl-verify-full.md) | [`SEC-2A-05-result.md`](./SEC-2A-05-result.md) | Resolved |
| **6** | `SEC-2A-06` | Should Fix | `PostgresRepository` Parity & `target_service` Sync Holdovers | [`SEC-2A-06-postgres-parity-and-target-sync-holdovers.md`](./SEC-2A-06-postgres-parity-and-target-sync-holdovers.md) | [`SEC-2A-06-result.md`](./SEC-2A-06-result.md) | Resolved |

---

## Reconciliation & Verification Summary (All 6 Issues Resolved Locally)

- `SEC-2A-01`–`SEC-2A-06` remediation plans (`SEC-2A-*.md`), result reports (`SEC-2A-*-result.md`), and tests are stored locally under `supporting files/`.
- Final verification gate run after all code & test edits:
  - `.venv\Scripts\python.exe -m pytest "supporting files/testing/unit" -q` → `76 passed, 1 warning in 21.08s`
  - `node --test "supporting files/testing/unit/test_console.mjs"` → `17 passed, 0 failed`
  - `npm --prefix frontend run build` → `1542 modules transformed`, built in `3.73s`
  - `node "supporting files/testing/verification/check_bundle_size.mjs"` → `Verified 21 JavaScript chunks. Largest: 230.49 kB. All palette values present.`
  - Note on remaining hosted scope: live Supabase `DATABASE_URL` (`?sslmode=verify-full` & RLS/DLQ DB execution) and hosted OAuth/MFA TOTP round-trips require external credentials documented in [`deployment-and-recovery.md`](../../verification/deployment-and-recovery.md).

---

## Global Invariants Preserved Across Every Issue

1. Existing `local_dev` offline developer mode (`PUSHER_MODE=local_dev`, `PUSHER_OFFLINE_DEV=true` on loopback) continues working for authorized local dev flows while remaining strictly forbidden in `production`.
2. Production PostgreSQL remains isolated from SQLite (`_require_local_sqlite_allowed()`), multi-tenant `user_id` isolation holds on every read/write/WS stream, and 48h `pusher_guard.py` + `revoked_guard_ids` security invariants remain strict.
3. No uncommissioned scope bloat (`YAGNI`), no `dangerouslySetInnerHTML`, no Playwright/Selenium/Puppeteer, Vite chunks `< 500 kB`, and `verify_docs_integrity.py` stays green after every step.
