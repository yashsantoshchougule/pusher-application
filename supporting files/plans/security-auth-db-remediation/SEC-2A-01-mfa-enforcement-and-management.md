# SEC-2A-01 — MFA / 2FA (`Clause #58`) is Client-Only & Incomplete

**Priority:** Must Fix (#1 in [Master Report](./00-master-report.md))  
**Governing Clauses:** `103` Clause `#58` (2FA / MFA), Clause `#55` (Session Integrity), [`01_auth_profile_and_multi_tenant_isolation.md`](../../pusher%20features%20and%20details/01_auth_profile_and_multi_tenant_isolation.md)

---

## 1. Problem, Visible Impact & Root Cause

1. **Client-Only MFA Enforcement (Backend Bypass):**
   - `jwks_verifier.verify_token` parses `aal` (`"aal1"` / `"aal2"`) and `mfa_verified`, and `App.jsx` prompts for a 6-digit TOTP code when Supabase reports `currentLevel === "aal1"` and `nextLevel === "aal2"`.
   - **Root Cause:** `backend/api/auth_deps.py` (`resolve_operator`) never verifies whether an operator presenting an `aal1` JWT has enrolled verified MFA factors. Anyone replaying or intercepting a pre-MFA `aal1` access token immediately bypasses the frontend TOTP screen and gains full access to REST APIs (`/api/session`, `/api/load/start`, `/api/profile`, etc.) and `/api/load/ws`.
   - **Frontend Boot Race:** `frontend/src/App.jsx` currently calls `GET /api/session` *before* checking `supabase.auth.mfa.getAuthenticatorAssuranceLevel()`. Once the backend enforces MFA on `aal1` tokens, calling `/api/session` first would fail with `HTTP 403` before `AuthPage` can show the TOTP challenge form.
2. **Incomplete Factor Management in Profile UI:**
   - **Root Cause:** `AuthenticatorSettings` in `frontend/src/pages/workspace/ProfileView.jsx` never calls `supabase.auth.mfa.listFactors()` on mount. Enrolled users cannot see their verified TOTP factors or unenroll/disable them, and stale `unverified` TOTP factors left over from an abandoned enrollment can block re-enrolling in GoTrue.

---

## 2. Expected Behavior & Acceptance Criteria

1. When an operator's verified JWT has `mfa_verified == True` (`aal == "aal2"` or `amr` includes `"totp"` / `"webauthn"`), access succeeds immediately with zero extra GoTrue calls.
2. When a JWT is `aal1` (`not user.mfa_verified`):
   - Reject immediately (`HTTP 403 Forbidden`, `WWW-Authenticate: Bearer error="mfa_required"`) if JWT claims/metadata indicate verified MFA factors or required MFA (`claims.factors`, `app_metadata.mfa_required`, `app_metadata.mfa_enabled`).
   - When Supabase Auth is configured (`supabase_url` + `supabase_publishable_key`), query `/auth/v1/user` (cached cleanly per token SHA-256 digest for 60s to avoid per-request GoTrue amplification) and extract both `email_confirmed_at` and `factors`. If any factor has `status == "verified"`, reject with `HTTP 403` (`mfa_required`).
   - Fail closed (`HTTP 503`) in `PUSHER_MODE=production` if Supabase factor verification fails with an unreachable provider error, while rejecting `401`/`403` provider responses immediately.
3. In `frontend/src/App.jsx`, check `supabase.auth.mfa.getAuthenticatorAssuranceLevel()` *before* calling `/api/session` so `aal1 -> aal2` sessions open the authenticator prompt smoothly without hitting a `403` first.
4. In `frontend/src/pages/workspace/ProfileView.jsx`, call `supabase.auth.mfa.listFactors()`, display enrolled verified factors with a confirmed remove/disable control, and clean up stale `unverified` TOTP factors before enrolling a new one.

---

## 3. Detailed Implementation Prompt & Ordered Steps

1. **Extract pure frontend MFA helper (`frontend/src/lib/mfaFactors.js`):**
   - Add pure testable helpers `summarizeMfaFactors(data)` (returning `{ verified, unverified }`) and `enrollCleanTotp(mfaApi)` (calling `listFactors`, cleaning any stale `unverified` TOTP factor, then calling `enroll({ factorType: 'totp' })`) so Node unit tests verify behavior deterministically.
2. **Backend MFA Assurance Enforcement (`backend/api/auth_deps.py`):**
   - Unify Supabase `/auth/v1/user` inspection into a bounded, concurrency-limited (`_user_info_slots`), TTL-cached (`60s`, keyed by `hashlib.sha256(token.encode()).hexdigest()`, capped at `2048` entries) helper `_fetch_supabase_user(token)` supporting both `email_confirmed_at` and `factors`.
   - Enforce MFA inside `resolve_operator` (covering both REST `require_operator` and `WS /api/load/ws`): check token claims/metadata first, then `_fetch_supabase_user` whenever `not user.mfa_verified` or `not user.email_confirmed`. Reject unverified `aal1` tokens when verified MFA factors exist (`HTTP 403`, `Bearer error="mfa_required"`). Fail closed (`503`) on transport failures in `production`.
   - Export cache clear helper for deterministic unit tests and keep `local_dev` offline loopback bypass isolated cleanly.
3. **Frontend Login & Profile Factor Lifecycle (`frontend/src/App.jsx`, `frontend/src/pages/workspace/ProfileView.jsx`):**
   - Reorder `App.jsx` `reconcile()` to verify assurance level (`getAuthenticatorAssuranceLevel`) prior to calling `/api/session`.
   - Upgrade `AuthenticatorSettings` in `ProfileView.jsx` to load `listFactors()` on mount, display enrolled factors + confirmation-gated **Remove authenticator**, and use `enrollCleanTotp`.
4. **Tests & Verification:**
   - Update unit test fixtures in `test_part2_control_plane_auth.py`, `test_part3_target_verification_and_guard.py`, and `test_part4_load_engine_and_breakers.py` so offline mocked unit suites explicitly clear `supabase_publishable_key` (matching CI), and add dedicated backend tests covering `aal1` with verified GoTrue `factors` -> `403`, `aal2` -> `200`, claim-level `mfa_required`, WS `1008` rejection for `aal1` with MFA, and `production` fail-closed `503`.
   - Add JS unit tests in `supporting files/testing/unit/test_console.mjs` covering `summarizeMfaFactors` and `enrollCleanTotp`.
   - Run: `verify_docs_integrity.py`, `node --test`, `pytest`, and `npm --prefix frontend run build`.
