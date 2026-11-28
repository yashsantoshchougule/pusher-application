# AUD-04 JWT verification makes excessive provider calls and retains stale keys

**Priority:** Must fix, fourth in [the master audit](00-master-audit.md).

## Implementation prompt

1. Coordinate JWKS refresh with a lock and track cache age on the monotonic clock. Limit refresh attempts for unknown key IDs and after failure. Keep the normal forced refresh on key rotation.
2. Replace the cache on a successful empty JWKS result. Use stale keys only inside the configured validity window. Return a bounded provider error without internal URLs or provider exceptions when no valid cache is available.
3. Bound normal authenticated API operations using the existing API rate limiter, and bound concurrent email-confirmation fallback calls. Leave offline loopback on its existing path.
4. Test normal rotation, concurrent refresh coalescing, an empty trusted key set, and expired cache behavior with synthetic keys and a fake provider. Run Part 2 and adjacent authentication tests.
