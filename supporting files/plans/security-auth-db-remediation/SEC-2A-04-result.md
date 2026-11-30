# SEC-2A-04 - Dead / Divergent Auth Routes & Weak Profile Validation (`Clause #48`)

## Issue
- **ID:** `SEC-2A-04` (`Must Fix`, #4 in [Master Report](./00-master-report.md))
- **Symptom:** `extract_bearer_token` (`backend/core/security.py`) accepted ambient auth cookies for `get_current_user` routes (`/api/auth/{me,verified-only,admin-only}`) while `require_operator` rejected cookies; `verify_active_auth_token` omitted MFA assurance checks and `/auth/v1/user` confirmation fallback; and `ProfileUpdateRequest` (`backend/api/profile_router.py`) silently truncated oversized profile strings rather than rejecting with `HTTP 422`.
- **Impact:** Cookie tokens bypassed Bearer-only CSRF expectations on `/api/auth/*`, `aal1` tokens with enrolled MFA passed `/verify-token` and `/admin-only`, and `PUT /api/profile` violated `Clause #48` strict input bounds.

## How it occurred
1. `security.extract_bearer_token` read `sb-access-token` and `supabase-auth-token` cookies when `Authorization` was absent.
2. `auth_deps.verify_active_auth_token` and `resolve_operator` maintained duplicate token-check logic, and `ProfileUpdateRequest` omitted `max_length` constraints on 7 string fields even though `sanitize_profile_data` sliced them.

## How it was solved
- **Plan:** [`SEC-2A-04-auth-route-parity-and-profile-validation.md`](./SEC-2A-04-auth-route-parity-and-profile-validation.md)
- **Bearer-only Extraction (`backend/core/security.py`):** Removed cookie fallback from `extract_bearer_token` and generalized its parameter to `HTTPConnection`.
- **Unified Auth Dependency Pipeline (`backend/api/auth_deps.py`):** Consolidated `verify_active_auth_token(..., allow_pending_deletion=False)` with MFA assurance + `/auth/v1/user` enrichment + completed/pending deletion tombstone handling (reused cleanly by `get_current_user` and `resolve_operator`), and upgraded `get_admin_user` to depend on `get_verified_user`.
- **Strict Profile Bounds (`backend/api/profile_router.py`):** Added `Field(default=None, max_length=...)` constraints on `email<=150`, `full_name<=100`, `username<=50`, `role_title<=80`, `organization<=100`, `github_username<=60`, and `bio_notes<=1000` (returning `HTTP 422`).

## Testing
- `.venv\Scripts\python.exe "supporting files/testing/unit/verify_docs_integrity.py"` → **exit `0`**: `VERIFIED OK: 24 files, 103 production clauses, 5 palette tokens, all links valid.`
- `.venv\Scripts\python.exe -m pytest "supporting files/testing/unit/test_part2_control_plane_auth.py" "supporting files/testing/unit/test_part3_target_verification_and_guard.py"` → **exit `0`**: `20 passed, 1 warning in 3.86s` (covering cookie auth rejection `401`, `/api/auth/verify-token` MFA `403`, `/api/auth/admin-only` email confirmation `403`, pending deletion `DELETE /api/profile` retry `200`, and `PUT /api/profile` `422` oversize validation).

## Result
- **Status:** `Resolved` in local verification.
