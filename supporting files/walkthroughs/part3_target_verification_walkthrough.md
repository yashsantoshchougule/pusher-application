# Walkthrough — Part 3: Target Verification, SSRF Defense, `PinnedSafeResolver` & 48h Guard

## 1. Deliverables Created
* **Blueprint:** [`plan_part3_target_verification_and_guard.md`](../plans/plan_part3_target_verification_and_guard.md).
* **SSRF, Port Policy & DNS Pinning:**
  - [`target_policy.py`](../../backend/core/target_policy.py) — Whitelists web ports `{80, 443, 8080, 8443}` on external targets, rejects obfuscated IPv4/IPv6 formats (`0x7f000001`, `0177.0.0.1`, `2130706433`, `127.1`, `::ffff:127.0.0.1`), blocks private/loopback/metadata (`169.254.169.254`) ranges, enforces `CheckedNetworkBackend` pre-dial DNS validation + `_ShardedAsyncConnectionPool`, and locks `sandbox_target` strictly to `PUSHER_MODE=local_dev`.
  - [`http_runner.py`](../../backend/core/http_runner.py) — Implements `PinnedSafeResolver` (with `SSRFPinnedResolver` alias), `_SSRFCheckedTCPConnector`, and `get_fast_loop_factory()` (`winloop`/`uvloop`).
  - [`dry_run_control.py`](../../backend/core/dry_run_control.py) — Cancels active dry runs immediately when a Guard expires or gets revoked.
* **48h Lockbox, 8 KB Probe & Router:**
  - [`target_service.py`](../../backend/core/target_service.py) — Streams at most `8,192 bytes` (`3.0s` timeout) for Project Name detection with at most 1 same-host `http:// -> https://` upgrade redirect, generates SHA-256 self-sealed `pusher_guard.py` (`PG-XXXX-48H`, CRLF-normalized checksum check), enforces transactional `3/24h` generation rate limit (`HTTP 429`), Kill-First (`HTTP 409`), device & host fingerprint lock (`HTTP 403` permanent burn in `revoked_guard_ids`), and rejects HTML `200 OK` SPA fallbacks on `/__pusher_verify`.
  - [`target_router.py`](../../backend/api/target_router.py), [`auth_deps.py`](../../backend/api/auth_deps.py), and [`main.py`](../../backend/main.py) — Exposes `/api/target/{validate-url,detect-name,project-name,validate-ssrf,generate-guard,verify,kill,status,waf-probe}` with per-request `target_scope` isolation and `sandbox_url: None` in `production`.
* **Test Suite:** [`test_part3_target_verification_and_guard.py`](../testing/unit/test_part3_target_verification_and_guard.py).

## 2. Verification Summary
* `py "supporting files/testing/unit/verify_docs_integrity.py"` → `VERIFIED OK: 23 files, 103 production clauses, 5 palette tokens, all links valid.`
* `uv lock --check` → `Resolved 74 packages in 2ms`
* `uv run python -m pytest "supporting files/testing/unit" -q` → `25 passed, 1 warning in 2.10s` (`5` Part 0 + `9` Part 1 + `6` Part 2 + `5` Part 3 tests)
* `uv run python -m pip_audit -r backend/requirements.txt` → `No known vulnerabilities found`
