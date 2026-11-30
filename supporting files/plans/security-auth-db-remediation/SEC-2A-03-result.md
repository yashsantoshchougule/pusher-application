# SEC-2A-03 - `production` Config Startup Check Allows Missing Admin/Auth Keys

## Issue
- **ID:** `SEC-2A-03` (`Must Fix`, #3 in [Master Report](./00-master-report.md))
- **Symptom:** `validate_runtime_settings` in `backend/core/config.py` allowed `PUSHER_MODE=production` startup even when `SUPABASE_SECRET_KEY` or `SUPABASE_PUBLISHABLE_KEY` was empty or left on `.env.example` placeholder strings.
- **Impact:** Misconfigured production deployments could boot healthy on `/healthz`, only to fail later with `HTTP 503` during `DELETE /api/profile` (GDPR account deletion) or skip `/auth/v1/user` verification checks.

## How it occurred
- `validate_runtime_settings` validated `DATABASE_URL`, `PUSHER_OFFLINE_DEV=false`, `SUPABASE_URL`, `SUPABASE_JWKS_URL`, and `ALLOWED_ORIGINS` when `cfg.is_production`, omitting startup checks on `supabase_publishable_key`, `supabase_secret_key`, and key reuse against `supabase_jwt_secret`.

## How it was solved
- **Plan:** [`SEC-2A-03-prod-supabase-key-validation.md`](./SEC-2A-03-prod-supabase-key-validation.md)
- Updated `validate_runtime_settings` in [`backend/core/config.py`](../../../backend/core/config.py) to reject empty or placeholder (`your_key_here`, `your_secret_key_here`, `your-`) `SUPABASE_PUBLISHABLE_KEY` and `SUPABASE_SECRET_KEY` values in `PUSHER_MODE=production`, as well as reuse of `SUPABASE_SECRET_KEY` inside `SUPABASE_JWT_SECRET`.
- Updated [`test_part2_control_plane_auth.py`](../../testing/unit/test_part2_control_plane_auth.py) (`test_startup_rejects_invalid_modes_and_origins`) using `_env_file=None` to verify rejection of missing, placeholder, and reused keys.

## Testing
- `.venv\Scripts\python.exe "supporting files/testing/unit/verify_docs_integrity.py"` → **exit `0`**: `VERIFIED OK: 24 files, 103 production clauses, 5 palette tokens, all links valid.`
- `.venv\Scripts\python.exe -m pytest "supporting files/testing/unit/test_part1_database_and_migrations.py" "supporting files/testing/unit/test_part2_control_plane_auth.py"` → **exit `0`**: `27 passed, 1 warning in 3.20s`.

## Result
- **Status:** `Resolved` in local verification.
