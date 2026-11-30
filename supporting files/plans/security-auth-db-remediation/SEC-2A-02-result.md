# SEC-2A-02 - OAuth Scopes, Config & Consent (`Clause #57`)

## Issue
- **ID:** `SEC-2A-02` (`Must Fix`, #2 in [Master Report](./00-master-report.md))
- **Symptom:** `AuthPage.jsx` omitted `options.scopes` when calling `supabase.auth.signInWithOAuth()`, never queried `/api/auth/oauth/config`, kept OAuth `/terms` acceptance only in local React state (never written to `user_metadata` unlike email sign-up), and `frontend/.env.example` listed unused `VITE_GOOGLE_CLIENT_ID` and `VITE_GITHUB_CLIENT_ID` variables.
- **Impact:** Requested OAuth scopes relied solely on external provider defaults, OAuth registrations lacked persisted `terms_version` consent records, and frontend config examples drifted from backend `/api/auth/oauth/config`.

## How it occurred
1. `frontend/src/pages/AuthPage.jsx` passed `{ redirectTo }` directly to `signInWithOAuth` without `scopes` and only tracked the consent checkbox inside component state.
2. `backend/api/auth_router.py` (`GET /api/auth/oauth/config`) only returned client IDs/flags without minimal scopes or `terms_version`, and `frontend/.env.example` carried leftover unused `VITE_*_CLIENT_ID` keys.

## How it was solved
- **Plan:** [`SEC-2A-02-oauth-scopes-config-and-consent.md`](./SEC-2A-02-oauth-scopes-config-and-consent.md)
- **Backend (`backend/api/auth_router.py`, `backend/main.py`):**
  - Published `OAUTH_MINIMAL_SCOPES` (`google: "openid email profile"`, `github: "read:user user:email"`) and `terms_version: "1"` via `GET /api/auth/oauth/config` while keeping zero client secrets exposed.
  - Surfaced `terms_version` on `UserProfileResponse` and `GET /api/session`.
- **Frontend (`frontend/src/lib/authSignup.js`, `frontend/src/pages/AuthPage.jsx`, `frontend/src/App.jsx`, `frontend/.env.example`):**
  - Added `oauthOptions(provider, origin, serverScopes)`, `savePendingOAuthTerms(version)`, and `persistPendingOAuthConsent(authApi, session)` to enforce minimal identity scopes and write accepted `terms_version` + `terms_accepted_at` cleanly into Supabase `user_metadata` upon OAuth callback.
  - Wired `AuthPage.jsx` to read `/api/auth/oauth/config` when cloud auth is configured and removed unused `VITE_GOOGLE_CLIENT_ID`/`VITE_GITHUB_CLIENT_ID` from `frontend/.env.example`.

## Testing
- `.venv\Scripts\python.exe "supporting files/testing/unit/verify_docs_integrity.py"` → **exit `0`**: `VERIFIED OK: 24 files, 103 production clauses, 5 palette tokens, all links valid.`
- `node --test "supporting files/testing/unit/test_console.mjs"` → **exit `0`**: `17 passed, 0 failed` (including `oauth options enforce minimal identity scopes and consent persistence records terms_version cleanly`).
- `.venv\Scripts\python.exe -m pytest "supporting files/testing/unit/test_part0_foundation.py" "supporting files/testing/unit/test_part2_control_plane_auth.py"` → **exit `0`**: `16 passed, 1 warning in 2.71s`.
- `npm --prefix frontend run build` → **exit `0`**: `1542 modules transformed`, built in `3.60s`, largest chunk `230.49 kB` (`< 500 kB`).

## Result
- **Status:** `Resolved` in local verification (live Google/GitHub OAuth redirect round-trip remains verified against staged Supabase OAuth providers per [`deployment-and-recovery.md`](../../verification/deployment-and-recovery.md)).
