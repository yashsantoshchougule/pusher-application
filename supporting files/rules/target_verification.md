# Target Verification, SSRF Defense & Abuse Prevention Rules

## 1. Core Security Law (Zero Unverified Attacks)
A multi-tenant load-testing web application exposed on the internet is a prime SSRF/DDoS risk if unauthenticated or unverified URLs are allowed.
* **Mandatory Rule**: Pusher **MUST NEVER** issue load-test traffic against any external target until domain ownership is cryptographically verified via an active **Pusher Guard** token tied to that exact origin (`scheme + host + port`) and operator account.

---

## 2. SSRF Blocklist, Port Restrictions & Anti-DNS-Rebinding (`PinnedSafeResolver`)

### Blocked Address Spaces (`PUSHER_MODE=production`)
* Loopback: `127.0.0.0/8`, `::1`, `localhost`
* Private Subnets: `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `fc00::/7` (ULA)
* Cloud Metadata & Link-Local: `169.254.0.0/16` (`169.254.169.254` AWS/GCP/Azure metadata), `fe80::/10`
* Restricted Ports: Allow standard HTTP/HTTPS web ports only (`80`, `443`, `8080`, `8443`). Block database, Redis, SSH, and internal ports (`22`, `3306`, `5432`, `6379`, `27017`, etc.).
* Reject obfuscated IP formats (`0x7f000001`, octal/decimal integer IPs, IPv6-mapped IPv4 `::ffff:127.0.0.1`) during target parsing (`target_policy.py`).

### Safe DNS Resolution & IP Pinning
* Resolve target DNS ahead of connection creation (`PinnedSafeResolver` inside `http_runner.py`).
* Verify **every** resolved A/AAAA address is non-private/globally routable before opening sockets.
* Pin the validated IP directly inside `aiohttp.TCPConnector` for the run's connection pool while keeping the original `Host` header + SNI hostname so TLS certificates verify cleanly without DNS rebinding attacks.

---

## 3. Sealed 48-Hour `pusher_guard.py` Lockbox Contract

1. **Challenge-Response Proof**: Operators generate `pusher_guard.py` from `2. Verify Target`, verify its displayed `SHA-256` digest, deploy `setup_pusher_guard(app)` on their target, and trigger `POST /api/target/verify` (`GET /__pusher_verify` challenge signed with per-target HMAC secret).
2. **48-Hour Expiry (`172,800s`)**: Guard validity hard-expires after 48 hours. Live runs inspect `_guard_remaining()` on requests and abort (`Guard verification expired`) if expiry crosses mid-test.
3. **3-Per-24-Hour Rate Limit**: Enforced atomically before modifying active state; a 4th generation attempt inside `86,400s` returns `HTTP 429 Too Many Requests`.
4. **Device Binding & Cross-Device Tombstone**: Guard IDs lock to the creator's `X-Pusher-Device-ID` fingerprint hash. Cross-device use or manual `Kill ID` permanently burns the `guard_id` inside `revoked_guard_ids` (`PostgreSQL` table in production, preventing reuse across any user forever).
5. **Single Active Verified Origin per Operator**: Verifying a new origin supersedes previous active tokens cleanly.
6. **Redirect & SPA Interception Guardrails**:
   - Permit at most one same-host `http:// -> https://` upgrade redirect on verification; block cross-domain redirects unconditionally (`allow_redirects=False` during load runs).
   - Reject HTML `200 OK` SPA fallback responses by matching exact JSON/challenge verification structure (`<!DOCTYPE html>` rejected).

---

## 4. `local_dev` Sandbox Isolation Rules
* `PUSHER_MODE=local_dev` enables the loopback sandbox (`/api/sandbox/target` + `/api/sandbox/login`, `/api/sandbox/items`, `/api/sandbox/checkout`) and explicitly allowlisted `PUSHER_SANDBOX_ORIGINS` (`http://127.0.0.1:8080`, `http://localhost:8080`).
* In `PUSHER_MODE=production`, sandbox endpoints and sandbox UI toggles **MUST be hidden/disabled** (`PUSHER_OFFLINE_DEV=false` enforced), preventing any operator from bypassing live verification or hammering the control plane host.
