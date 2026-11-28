# Feature 01 — Authentication, Operator Profile & Multi-Tenant Isolation

## Overview
Provides secure, multi-tenant operator onboarding, session management, legal terms consent, and persistent user preferences inside the authenticated Web Application shell (zero public brochure pages).

## Core Capabilities
1. **Supabase Authentication & OAuth (`auth_router.py`, `auth_deps.py`, `jwks_verifier.py`)**:
   - Supports Email/Password login & sign-up, Google OAuth, and GitHub OAuth.
   - Sign-up explicitly requires checkbox acceptance of `/terms` (`TermsPage.jsx`) across email, Google, and GitHub actions.
   - Password recovery handles `/auth/forgot` requests and `/auth/recovery` (`AccountRecoveryPage.jsx`) tokenized callbacks without turning recovery sessions into persistent operator sign-ins.
   - Backend validates JWT signatures via Supabase JWKS (`jwks_cache_ttl_seconds = 3600`) or secret, verifying `exp` expiry on REST requests and WebSocket telemetry connections (`code 1008` on expiry).
2. **Offline Local Dev Guard (`PUSHER_MODE=local_dev`)**:
   - Local loopback testing supports explicit `--offline` / `PUSHER_OFFLINE_DEV=true` developer sessions (`Continue offline`); strictly forbidden and refused if `PUSHER_MODE=production`.
3. **Operator Profile & Hardware Defaults (`profile_router.py`, `profile_service.py`, `ProfileView.jsx`)**:
   - Persists operator name, handle, and `default_ram_ceiling_mb` per `user_key`.
   - Enforces uniform minimum floor **`51 MB`** (`ge=51`, `le=MAX_RAM_BUDGET_MB`, slider `min="51"`) matching the load router admission rules.
   - Hosts session sign-out and account deletion/data export compliance hooks (`103` Clauses #84–#85).
4. **Cross-Tenant Data Isolation (`request_owner.py`)**:
   - Context-scoped `owner_id` isolates `active_target_state`, `test_runs`, `user_profiles`, `journey_configs`, and active `LoadEngine` / WebSocket broadcasts per verified operator.
   - CORS explicitly permits `X-Pusher-Device-ID` for device-bound guard enforcement.

## Key Endpoints
* `GET /api/auth/health` · `GET /api/auth/me` · `POST /api/auth/verify-token` · `GET /api/auth/oauth/config`
* `GET /api/profile` · `PUT /api/profile`
