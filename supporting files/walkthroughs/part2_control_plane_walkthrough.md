# Walkthrough — Part 2: Control Plane Boot, Supabase Auth, Profile & Host Quotas

## 1. Deliverables Created
* **Blueprint:** [`plan_part2_control_plane_and_auth.md`](../plans/plan_part2_control_plane_and_auth.md).
* **Core Control-Plane Modules:**
  - [`logging_utils.py`](../../backend/core/logging_utils.py) — Structured UTC JSON logs (`request_id`, `redact_user_id`, `method`, `path`, `status`, `latency_ms`) with Bearer/API-key/password scrubbing (`Clauses #34–#35, #88`).
  - [`system_limits.py`](../../backend/core/system_limits.py) — Cgroup v1/v2 + `psutil` host RAM clamping (`min * 0.75 <= 4096 MB`), 70% OS FD ceiling, `51 MB` floor parity, and per-tenant quota bounds.
  - [`security.py`](../../backend/core/security.py) — Memory-bounded (`max_tracked_keys = 20_000`) `SlidingWindowRateLimiter` and Bearer/cookie token extractor.
  - [`jwks_verifier.py`](../../backend/core/jwks_verifier.py) — `PyJWT` (`pyjwt==2.15.1`) `PyJWK` RS256/ES256/HS256 verification, `3600s` JWKS cache with exponential backoff + jitter (`#21`), `alg=none` rejection, and `aal`/`mfa_verified` extraction (`#58`).
  - [`supabase_admin.py`](../../backend/core/supabase_admin.py) — Backend-only admin client supporting `get_user`, `is_user_active`, `delete_user` (`#84`), and `check_health`.
  - [`profile_service.py`](../../backend/core/profile_service.py) — Dual-backend PostgreSQL + `local_dev` SQLite profile CRUD (`>= 51 MB`), operator account deletion (retaining global burned-guard tombstones), and scoped JSON data export (`#84–#85`).
* **FastAPI Routers & Entrypoint:**
  - [`auth_deps.py`](../../backend/api/auth_deps.py), [`auth_router.py`](../../backend/api/auth_router.py), [`profile_router.py`](../../backend/api/profile_router.py), [`system_router.py`](../../backend/api/system_router.py), and [`main.py`](../../backend/main.py) — `/api/auth/*` (plus `/api/v1/auth/*` alias), `/api/profile`, `/api/profile/export`, `DELETE /api/profile`, `/api/system/limits`, `/healthz`, `/readyz`, `/api/session`, CSP + security headers, strict CORS (`X-Pusher-Device-ID`), and fail-fast `production` lifespan validation.
* **Test Suite:** [`test_part2_control_plane_auth.py`](../testing/unit/test_part2_control_plane_auth.py).

## 2. Verification Summary
* `py "supporting files/testing/unit/verify_docs_integrity.py"` → `VERIFIED OK: 23 files, 103 production clauses, 5 palette tokens, all links valid.`
* `uv lock --check` → `Resolved 74 packages in 1ms`
* `uv run python -m pytest "supporting files/testing/unit" -q` → `20 passed, 1 warning in 1.59s` (`5` Part 0 + `9` Part 1 + `6` Part 2 tests)
* `uv run python -m pip_audit -r backend/requirements.txt` → `No known vulnerabilities found`
