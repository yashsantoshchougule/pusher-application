# SEC-2A-01 - MFA / 2FA (`Clause #58`) is Client-Only & Incomplete

## Issue
- **ID:** `SEC-2A-01` (`Must Fix`, #1 in [Master Report](./00-master-report.md))
- **Symptom:** Backend `resolve_operator` accepted single-factor `aal1` JWTs for accounts with enrolled verified TOTP factors, `App.jsx` called `/api/session` before checking MFA assurance level, and `AuthenticatorSettings` in `ProfileView.jsx` never called `listFactors()`, hiding active TOTP factors and blocking factor removal or re-enrollment after interrupted setup.
- **Impact:** Any pre-challenge `aal1` session token could bypass the client MFA screen across REST and `/api/load/ws`, and enrolled operators had no UI to inspect or unenroll TOTP factors.

## How it occurred
1. `jwks_verifier.verify_token` extracted `aal` and `mfa_verified`, but `auth_deps.resolve_operator` only checked `email_confirmed` and omitted any verification of JWT MFA metadata or GoTrue user `factors`.
2. `App.jsx` queried `/api/session` prior to calling `supabase.auth.mfa.getAuthenticatorAssuranceLevel()`.
3. `ProfileView.jsx` initialized `AuthenticatorSettings` with empty local state (`factor = null`) instead of reading `supabase.auth.mfa.listFactors()`.

## How it was solved
- **Plan:** [`SEC-2A-01-mfa-enforcement-and-management.md`](./SEC-2A-01-mfa-enforcement-and-management.md)
- **Backend (`backend/api/auth_deps.py`):**
  - Added claim/metadata check `_token_claims_require_mfa(user)` and unified bounded 30s-cached `/auth/v1/user` factor + email confirmation lookup `_fetch_supabase_user_flags(token, user_id)` inside `resolve_operator` (protecting both REST `require_operator` and `WS /api/load/ws`).
  - Rejects `aal1` tokens (`HTTP 403 Forbidden`, `WWW-Authenticate: Bearer error="mfa_required"`) whenever a verified MFA factor or `mfa_required`/`mfa_enabled` flag exists, and fails closed (`HTTP 503`) on provider lookup failure in `PUSHER_MODE=production`.
- **Frontend (`frontend/src/lib/mfaFactors.js`, `frontend/src/App.jsx`, `frontend/src/pages/workspace/ProfileView.jsx`):**
  - Reordered `App.jsx` `reconcile()` to inspect `getAuthenticatorAssuranceLevel()` before invoking `/api/session` so `aal1 -> aal2` prompts render cleanly.
  - Added pure helpers `summarizeMfaFactors` and `enrollCleanTotp` and upgraded `AuthenticatorSettings` in `ProfileView.jsx` to list verified TOTP factors, unenroll existing factors with confirmation, and clean stale unverified factors before enrolling.

## Testing
- `.venv\Scripts\python.exe "supporting files/testing/unit/verify_docs_integrity.py"` → **exit `0`**: `VERIFIED OK: 24 files, 103 production clauses, 5 palette tokens, all links valid.`
- `node --test "supporting files/testing/unit/test_console.mjs"` → **exit `0`**: `16 passed, 0 failed` (including `mfa factor helpers separate verified factors and clean up stale unverified enrollments`).
- `.venv\Scripts\python.exe -m pytest "supporting files/testing/unit/test_part2_control_plane_auth.py" "supporting files/testing/unit/test_part3_target_verification_and_guard.py" "supporting files/testing/unit/test_part4_load_engine_and_breakers.py"` → **exit `0`**: `44 passed, 1 warning in 20.32s` (including `test_mfa_assurance_enforced_server_side_for_rest_and_ws` using a mocked GoTrue `/auth/v1/user` responder).
- `npm --prefix frontend run build` → **exit `0`**: `1542 modules transformed`, built in `4.59s`, largest chunk `230.49 kB` (`< 500 kB`).

## Result
- **Status:** `Resolved` in local verification (live hosted Supabase TOTP round-trip remains part of staging acceptance in [`deployment-and-recovery.md`](../../verification/deployment-and-recovery.md)).
