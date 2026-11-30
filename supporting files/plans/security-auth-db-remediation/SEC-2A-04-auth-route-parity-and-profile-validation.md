# SEC-2A-04 — Dead / Divergent Auth Routes & Weak Profile Validation (`Clause #48`)

**Priority:** Must Fix (#4 in [Master Report](./00-master-report.md))  
**Governing Clauses:** `103` Clauses `#48` (Input Validation), `#51` (CSRF / Bearer Auth), [`01_auth_profile_and_multi_tenant_isolation.md`](../../pusher%20features%20and%20details/01_auth_profile_and_multi_tenant_isolation.md)

---

## 1. Problem, Visible Impact & Root Cause

1. **Divergent Token Verification Paths & Cookie Extraction (`auth_deps.py` & `security.py`):**
   - `extract_bearer_token` (`backend/core/security.py`) falls back to reading `sb-access-token` and `supabase-auth-token` cookies, allowing `get_current_user`-backed `/api/auth/{me,verified-only,admin-only}` endpoints to accept cookies while `resolve_operator` enforces `Authorization: Bearer`.
   - `verify_active_auth_token` (used by `/api/auth/me`, `/api/auth/verify-token`, `/api/auth/verified-only`, `/api/auth/admin-only`) omits MFA assurance (`_token_claims_require_mfa`, `/auth/v1/user` factor enforcement) and email-confirmation fallback that `resolve_operator` enforces on `/api/session`.
2. **Silent Truncation Instead of `422` Validation on `ProfileUpdateRequest` (`Clause #48`):**
   - `backend/api/profile_router.py` (`ProfileUpdateRequest`) specifies `max_length` only on `contact_email` and `avatar_url`. Oversized `full_name`, `username`, `role_title`, `organization`, `github_username`, or `bio_notes` pass Pydantic validation (`200 OK`) and are silently sliced off in `profile_service.sanitize_profile_data`.

---

## 2. Expected Behavior & Acceptance Criteria

1. `extract_bearer_token` strictly requires `Authorization: Bearer <token>` and rejects cookies cleanly (`401`), shared uniformly by `get_current_user` and `resolve_operator`.
2. `verify_active_auth_token` and `resolve_operator` share the unified GoTrue enrichment + MFA assurance enforcement path (`mfa_required` -> `403`, `/auth/v1/user` email-confirmation parity) while keeping Documented Feature `01` `/api/auth/{health,me,verify-token,verified-only,admin-only,oauth/config}` contracts intact.
3. `get_admin_user` requires a verified email + MFA-satisfied operator before granting admin access.
4. `ProfileUpdateRequest` enforces explicit `Field(default=None, max_length=...)` bounds (`email<=150`, `full_name<=100`, `username<=50`, `role_title<=80`, `organization<=100`, `github_username<=60`, `bio_notes<=1000`, plus `contact_email<=254`, `avatar_url<=300`), returning `HTTP 422` when exceeded.

---

## 3. Detailed Implementation Prompt & Ordered Steps

1. Update `extract_bearer_token` in `backend/core/security.py` to accept only `Authorization: Bearer <token>`.
2. Refactor `backend/api/auth_deps.py` so `verify_active_auth_token` enforces MFA + `/auth/v1/user` enrichment consistently, `resolve_operator` reuses `extract_bearer_token` + `verify_active_auth_token`, and `get_admin_user` depends on `get_verified_user`.
3. Update `ProfileUpdateRequest` in `backend/api/profile_router.py` with explicit `max_length` constraints matching `profile_service.sanitize_profile_data` and `ProfileView.jsx`.
4. Add unit tests in `supporting files/testing/unit/test_part2_control_plane_auth.py` verifying cookie auth rejection (`401`), MFA/email parity on `/api/auth/verify-token` & `/verified-only`, and `HTTP 422` rejection on oversized profile fields.
5. Run `verify_docs_integrity.py`, `pytest`, `node --test`, and `npm --prefix frontend run build`.
