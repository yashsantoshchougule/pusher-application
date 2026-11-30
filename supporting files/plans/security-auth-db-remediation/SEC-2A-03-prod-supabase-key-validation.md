# SEC-2A-03 — `production` Config Startup Check Allows Missing Admin/Auth Keys

**Priority:** Must Fix (#3 in [Master Report](./00-master-report.md))  
**Governing Clauses:** `103` Clauses `#68` (Dev vs Prod Isolation), `#84` (Account Deletion), [`01_auth_profile_and_multi_tenant_isolation.md`](../../pusher%20features%20and%20details/01_auth_profile_and_multi_tenant_isolation.md)

---

## 1. Problem, Visible Impact & Root Cause

1. **Missing Startup Enforcement for Auth Keys in Production:**
   - `backend/core/config.py` (`validate_runtime_settings`) validates `DATABASE_URL`, `PUSHER_OFFLINE_DEV=false`, `SUPABASE_URL`, `SUPABASE_JWKS_URL`, and `ALLOWED_ORIGINS` when `PUSHER_MODE=production`.
   - **Root Cause:** `validate_runtime_settings` never verifies `SUPABASE_PUBLISHABLE_KEY` or `SUPABASE_SECRET_KEY` (nor rejects `.env.example` placeholder strings).
   - **Impact:** A misconfigured production container starts cleanly, only to fail later at runtime with `HTTP 503` on GDPR account deletion (`DELETE /api/profile` -> `supabase_admin.delete_user` returning `False`) and fail/bypass `/auth/v1/user` MFA & email confirmation fallback checks (`resolve_operator`).

---

## 2. Expected Behavior & Acceptance Criteria

1. When `PUSHER_MODE=production`, `validate_runtime_settings(cfg)` raises `RuntimeError` on startup if:
   - `SUPABASE_PUBLISHABLE_KEY` is blank or contains template placeholder markers (`sb_publishable_your_key_here`).
   - `SUPABASE_SECRET_KEY` is blank or contains template placeholder markers (`sb_secret_your_secret_key_here`).
   - Optional `SUPABASE_JWT_SECRET` reuses the exact same string as `SUPABASE_SECRET_KEY`.
2. In `PUSHER_MODE=local_dev`, offline loopback development and isolated unit suites continue booting cleanly without requiring production keys.

---

## 3. Detailed Implementation Prompt & Ordered Steps

1. Update `validate_runtime_settings` in `backend/core/config.py` to validate non-empty, non-placeholder `supabase_publishable_key` and `supabase_secret_key` (plus non-reuse of `supabase_secret_key` in `supabase_jwt_secret`) when `cfg.is_production`.
2. Update `test_startup_rejects_invalid_modes_and_origins` in `supporting files/testing/unit/test_part2_control_plane_auth.py` with `_env_file=None` to exercise valid keys plus missing, placeholder, and reused key rejection.
3. Run `verify_docs_integrity.py`, `pytest` (`test_part1` + `test_part2` + full suite), `node --test`, and `npm --prefix frontend run build`.
