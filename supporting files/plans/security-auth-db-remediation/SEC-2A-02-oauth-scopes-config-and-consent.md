# SEC-2A-02 — OAuth Scopes, Config & Consent (`Clause #57`)

**Priority:** Must Fix (#2 in [Master Report](./00-master-report.md))  
**Governing Clauses:** `103` Clause `#57` (OAuth Scopes), Clause `#86` (Terms Acceptance), [`01_auth_profile_and_multi_tenant_isolation.md`](../../pusher%20features%20and%20details/01_auth_profile_and_multi_tenant_isolation.md)

---

## 1. Problem, Visible Impact & Root Cause

1. **OAuth Omits Explicit Minimal Scopes:**
   - `frontend/src/pages/AuthPage.jsx` calls `supabase.auth.signInWithOAuth({ provider, options: { redirectTo } })` without specifying minimal `options.scopes`, leaving requested scopes up to external provider defaults rather than explicitly bounding Google (`openid email profile`) and GitHub (`read:user user:email`).
2. **Backend `/api/auth/oauth/config` Unused & Dead `VITE_*_CLIENT_ID` Env Vars:**
   - `backend/api/auth_router.py` exposes `GET /api/auth/oauth/config`, while `frontend/.env.example` declares `VITE_GOOGLE_CLIENT_ID` and `VITE_GITHUB_CLIENT_ID` that no frontend file ever reads.
   - `GET /api/auth/oauth/config` does not publish minimal per-provider `scopes` or active `terms_version`.
3. **OAuth `/terms` Consent Is UI-Only:**
   - Email sign-up (`authSignup.js`) persists `terms_version: '1'` into Supabase `user_metadata`, whereas OAuth (`AuthPage.jsx`) checks `consent` only in React component state before redirecting, leaving no recorded `terms_version` in Supabase `user_metadata`.

---

## 2. Expected Behavior & Acceptance Criteria

1. `GET /api/auth/oauth/config` returns minimal `scopes` (`google: "openid email profile"`, `github: "read:user user:email"`) and `terms_version: "1"` alongside existing client-safe fields (`google_client_id`, `github_client_id`, `has_google_secret`, `has_github_secret`), exposing zero secrets.
2. `frontend/.env.example` removes dead `VITE_GOOGLE_CLIENT_ID` and `VITE_GITHUB_CLIENT_ID` variables while preserving `VITE_SUPABASE_URL` and `VITE_SUPABASE_ANON_KEY`.
3. `AuthPage.jsx` loads OAuth configuration cleanly from `GET /api/auth/oauth/config` when cloud auth is active, passes explicit minimal identity `scopes` via `oauthOptions(provider, origin, serverScopes)`, and records accepted `terms_version` in `sessionStorage` prior to redirect.
4. `App.jsx` reconciles any pending OAuth `terms_version` consent into Supabase `user_metadata` (`auth.updateUser({ data: { terms_version, terms_accepted_at } })`) upon authenticated callback if not already recorded, and `UserProfileResponse` (`/api/auth/me`) + `/api/session` surface `terms_version`.

---

## 3. Detailed Implementation Prompt & Ordered Steps

1. **Backend OAuth Config & Response Metadata (`backend/api/auth_router.py`, `backend/main.py`):**
   - Define `OAUTH_MINIMAL_SCOPES = {"google": "openid email profile", "github": "read:user user:email"}` and include `"scopes": OAUTH_MINIMAL_SCOPES` and `"terms_version": "1"` in `GET /api/auth/oauth/config`.
   - Expose `terms_version: str | None` on `UserProfileResponse` and `/api/session` cleanly from `user.metadata.get("terms_version")`.
2. **Frontend OAuth Helpers (`frontend/src/lib/authSignup.js`):**
   - Add `MINIMAL_OAUTH_SCOPES`, `oauthOptions(provider, origin, scopesByProvider)`, `savePendingOAuthTerms(version)`, and `persistPendingOAuthConsent(authApi, session)` with safe `sessionStorage` fallbacks.
3. **Frontend Auth Gate & Env Cleanup (`frontend/src/pages/AuthPage.jsx`, `frontend/src/App.jsx`, `frontend/.env.example`):**
   - Fetch `/api/auth/oauth/config` on mount in `AuthPage.jsx` when `supabase` is active; pass resolved `scopes` and save pending OAuth terms before calling `supabase.auth.signInWithOAuth`.
   - Persist pending OAuth terms in `App.jsx` `reconcile(session)` cleanly before fetching `/api/session`.
   - Remove unused `VITE_GOOGLE_CLIENT_ID` and `VITE_GITHUB_CLIENT_ID` from `frontend/.env.example`.
4. **Tests & Verification:**
   - Extend `test_part2_control_plane_auth.py` to verify minimal `scopes` and `terms_version` in `/api/auth/oauth/config` and `terms_version` in `/api/session` / `/api/auth/me`.
   - Extend `test_console.mjs` to test `oauthOptions` minimal scopes (rejecting unknown providers) and `persistPendingOAuthConsent` idempotency.
   - Run `verify_docs_integrity.py`, `node --test`, `pytest`, and `npm --prefix frontend run build`.
