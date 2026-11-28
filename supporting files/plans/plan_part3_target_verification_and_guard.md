# Implementation Plan — Part 3: Target Verification, SSRF Defense, `PinnedSafeResolver` & 48h `pusher_guard.py`

> Governed by [`operational_directive_research_and_verification.md`](../rules/operational_directive_research_and_verification.md), [`target_verification.md`](../rules/target_verification.md), [`production_readiness_103_clauses.md`](../rules/production_readiness_103_clauses.md) (`#8–#10`, `#17`, `#20`, `#53`, `#56`, `#60`, `#83`), and [`02_target_verification_ssrf_and_pusher_guard.md`](../pusher%20features%20and%20details/02_target_verification_ssrf_and_pusher_guard.md).

---

## 1. Goal & Security Hardening Over Prototype
Prevent unauthorized third-party load traffic and all SSRF / DNS-rebinding vectors before load execution:
1. **Strict Port Whitelist & Obfuscated-IP Rejection (`target_policy.py`):**
   - Allow external target ports strictly from `{80, 443, 8080, 8443}` (blocking SSH/DB/Redis/internal ports like `22`, `3306`, `5432`, `6379`, `27017`).
   - Reject obfuscated IPv4/IPv6 formats (`0x7f000001`, octal `0177.0.0.1`, decimal integer `2130706433`, short-form `127.1`, `::ffff:127.0.0.1`) and block loopback, private RFC1918, ULA, multicast, and cloud metadata (`169.254.169.254`) on external targets.
2. **`PinnedSafeResolver` & `_SSRFCheckedTCPConnector` (`backend/core/http_runner.py`):**
   - Resolve DNS once with 60s single-flight cache, validate every returned IP against the SSRF blocklist, and pin the validated IP while preserving `Host` + SNI.
   - Provide `SSRFPinnedResolver = PinnedSafeResolver` compatibility alias.
3. **8 KB Project Name Probe & Single-Upgrade Redirect Policy (`target_service.py`):**
   - Probe HTML `<meta property="og:site_name">`, `<meta name="application-name">`, or `<title>` within strictly `8,192 bytes` (`3.0s` timeout), allowing at most one same-host `http:// -> https://` upgrade redirect and falling back cleanly to hostname.
   - Reject HTML `200 OK` SPA fallbacks (`<!DOCTYPE html>` / non-JSON) on `/__pusher_verify`.
4. **Sealed 48h `pusher_guard.py` Lockbox & Atomic `3/24h` Quota:**
   - Generate per-operator HMAC-signed `pusher_guard.py` (`PG-XXXX-48H`, SHA-256 self-seal, `172,800s` expiry), backed by Part 1's transactional `issue_guard_atomically` (`3/24h` -> `HTTP 429`), Kill-First (`HTTP 409`), `X-Pusher-Device-ID` binding + host fingerprint lock (`HTTP 403` burn on mismatch), and permanent `revoked_guard_ids` tombstone.
5. **Dual Postgres + `local_dev` Isolation & Sandbox Gating:**
   - `sandbox_target` and `sandbox_url` stay disabled/hidden in `PUSHER_MODE=production`.
   - Hook `target_scope` cleanup cleanly into `auth_deps.require_operator`.

## 2. Planned Files
* `backend/core/dry_run_control.py`
* `backend/core/target_policy.py`
* `backend/core/http_runner.py` (`PinnedSafeResolver`, `_SSRFCheckedTCPConnector`, `get_fast_loop_factory` — extended with `AiohttpLoadClient` in Part 4)
* `backend/core/target_service.py`
* `backend/api/target_router.py`
* `backend/api/auth_deps.py` (hook `target_scope` context reset) & `backend/main.py` (mount `target_router`)
* `supporting files/testing/unit/test_part3_target_verification_and_guard.py`
