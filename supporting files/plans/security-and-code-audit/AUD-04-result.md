# AUD-04 JWT verification makes excessive provider calls and retains stale keys

**Status:** Resolved in local verification.

JWKS downloads are coordinated with a refresh lock. Unknown keys share a refresh cooldown. A valid empty response invalidates cached keys, and expired keys are rejected if the provider is unavailable. The authenticated operator path now has a rate limit and bounds concurrent email-confirmation requests.

- Plan: [AUD-04](AUD-04-jwks-refresh.md). Master: [audit](00-master-audit.md).
- Seven Part 2 tests passed. Local fixtures verified key rotation, refresh coalescing, empty JWKS handling, and fail-closed behavior after cache expiry. The provider was simulated.
