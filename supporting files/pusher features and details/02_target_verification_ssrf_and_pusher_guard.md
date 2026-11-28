# Feature 02 — Target Verification, SSRF Defense & Pusher Guard

## Overview
Prevents unauthorized third-party load generation and Server-Side Request Forgery (SSRF) by requiring cryptographic proof of origin ownership before allowing any external traffic.

## Core Capabilities
1. **URL & DNS Readiness Validation (`target_router.py`, `target_service.py`, `target_policy.py`)**:
   - Validates syntax, rejects obfuscated IPs (`0x7f000001`, octal/int, `::ffff:127.0.0.1`), enforces allowed web ports (`80, 443, 8080, 8443`), and checks public DNS resolution (`DNS_READY`).
   - Blocks loopback (`127.0.0.0/8`, `::1`), private LANs (`10/8`, `172.16/12`, `192.168/16`), and cloud metadata (`169.254.169.254`) unconditionally in `production` mode.
2. **8 KB Auto-Detect & Editable Project Name**:
   - Streams **at most 8,192 bytes (`8 KB`)** during target probe (`timeout 3.0s`) and closes immediately.
   - Extracts `<meta property="og:site_name">`, `<meta name="application-name">`, cleaned `<title>`, or sanitized hostname (`Pusher Sandbox` in sandbox mode).
   - Editable `PROJECT NAME` input on `2. Verify Target` and inline confirmation next to `START LOAD TEST` on `1. Dashboard`, persisted via `PUT /api/target/project-name` and saved on every run.
3. **Pinned Safe DNS Resolver (`PinnedSafeResolver`)**:
   - Resolves DNS once, validates every IP against the SSRF blocklist, pins the IP in `aiohttp.TCPConnector`, and retains the original `Host` header + SNI so TLS certificates pass while defeating DNS rebinding.
4. **Sealed 48-Hour `pusher_guard.py` Lockbox**:
   - Generates per-operator verification middleware (`PG-XXXX-48H`) with HMAC challenge secret, `SHA-256` digest check, 48-hour expiry (`172,800s`), and **3-per-24h rolling generation quota** (`HTTP 429` on 4th attempt).
   - **Device Binding**: Binds `guard_id` to creator `X-Pusher-Device-ID` hash; cross-device use triggers permanent burn (`DEVICE_MISMATCH_VIOLATION` -> `HTTP 403`).
   - **Permanent Burn Registry (`revoked_guard_ids`)**: Revoked (`Kill ID`), superseded, or violated tokens are tombstoned permanently across all accounts.
5. **Local Sandbox (`PUSHER_MODE=local_dev`)**:
   - Loopback sandbox (`/api/sandbox/target`, `/api/sandbox/login`, `/items`, `/checkout`) isolated exclusively to `local_dev` mode and hidden in `production`.

## Key Endpoints
* `POST /api/target/validate-url` · `POST /api/target/detect-name` · `PUT /api/target/project-name`
* `POST /api/target/validate-ssrf` · `POST /api/target/generate-guard` · `POST /api/target/verify`
* `POST /api/target/kill` · `GET /api/target/status` · `POST /api/target/waf-probe`
