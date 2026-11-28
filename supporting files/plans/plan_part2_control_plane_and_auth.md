# Implementation Plan — Part 2: Control Plane Boot, Supabase Auth, Operator Profile & Host/Container Quotas

> Governed by [`operational_directive_research_and_verification.md`](../rules/operational_directive_research_and_verification.md), [`architecture_and_standards.md`](../rules/architecture_and_standards.md), [`memory_management.md`](../rules/memory_management.md), [`team_collaboration.md`](../rules/team_collaboration.md), and [`production_readiness_103_clauses.md`](../rules/production_readiness_103_clauses.md) (`#16`, `#19–#21`, `#34–#43`, `#48`, `#50–#58`, `#83–#85`).
> Feature Spec: [`01_auth_profile_and_multi_tenant_isolation.md`](../pusher%20features%20and%20details/01_auth_profile_and_multi_tenant_isolation.md).

---

## 1. Goal & Upgrades Over Prototype
Stand up the hardened FastAPI multi-tenant control plane with **0 known CVEs** (`pyjwt[crypto]` replacing `python-jose`/`ecdsa`), container-aware cgroup RAM detection, non-blocking PostgreSQL/SQLite persistence, `/healthz` vs `/readyz` separation, structured secret-redacted JSON logging, and GDPR-compliant account deletion/data export (`#84–#85`).

## 2. Planned Modules
1. **`backend/core/logging_utils.py`**: Structured UTC JSON formatter (`request_id`, `user_id`, `method`, `path`, `status`, `latency_ms`) with strict Bearer/secret/password redaction (`#34–#35`).
2. **`backend/core/system_limits.py`**: Single source of truth for `BASE_ENGINE_RAM_MB = 50`, `RAM_PER_VU_MB = 0.20`, `MIN_RAM_FLOOR_MB = 51`, `MAX_P95_CEILING_MS = 8000`, `MAX_ERROR_PCT_CAP = 25.0`, OS FD cap (`70%`), Linux cgroup + `psutil` host RAM snapshot, and traffic schedule constants.
3. **`backend/core/security.py`**: Bounded `SlidingWindowRateLimiter` (`< 5 MB`, hard max-key eviction cap for 2,000+ user scale) and `extract_bearer_token`.
4. **`backend/core/jwks_verifier.py`**: Asymmetric (`ES256`/`RS256` via `PyJWK`) and optional `HS256` JWT verification using `PyJWT`, `3600s` JWKS cache with exponential backoff + jitter (`#21`), `exp` enforcement, `alg=none` rejection, and MFA `aal` claim extraction (`#58`).
5. **`backend/core/supabase_admin.py`**: Backend-only `SUPABASE_SECRET_KEY` client supporting `get_user`, `is_user_active`, `delete_user` (`#84`), and `check_health` with bounded timeouts.
6. **`backend/core/profile_service.py`**: Async + sync dual-backend profile CRUD (`ge=51` MB parity), operator account deletion (`purge_operator_data` + Supabase admin cleanup), and scoped profile/history data export (`#85`).
7. **`backend/api/auth_deps.py`, `auth_router.py`, `profile_router.py`, `system_router.py` & `backend/main.py`**:
   - Auth endpoints at `/api/auth/{health,me,verify-token,verified-only,admin-only,oauth/config}` (plus `/api/v1/auth` alias for prototype parity).
   - Profile endpoints `GET/PUT/DELETE /api/profile` and `GET /api/profile/export`.
   - System limits `GET /api/system/limits` returning cgroup-clamped RAM & per-tenant quota metadata.
   - `GET /healthz` (process alive), `GET /readyz` (PostgreSQL pool / local DB readiness check), `GET /api/session`, CSP + security headers, strict CORS (`X-Pusher-Device-ID`), and fail-fast `production` lifespan validation.
8. **`supporting files/testing/unit/test_part2_control_plane_auth.py`**: Automated tests covering JWT/JWKS, cgroup RAM clamping, `/healthz` vs `/readyz`, profile `51 MB` floor, account deletion, data export, rate limiter bounds, secret redaction, and offline-dev production lockout.
