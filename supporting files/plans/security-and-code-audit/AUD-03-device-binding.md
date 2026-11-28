# AUD-03 Guard device binding is inconsistent

**Priority:** Must fix, third in [the master audit](00-master-audit.md).

## Implementation prompt

1. Normalize and bound device IDs in one helper. Require an explicit device for production live Guard operations. Keep the existing local compatibility fallback.
2. Prefer the designated device header and retain the legacy request-body field for Guard generation, verification and revocation.
3. Call the same device enforcement before load admission, journey dry runs and verified edge probes. Reject absent or invalid IDs and burn genuine mismatches without starting work.
4. Use a fake production repository and synthetic device IDs to check the authorization decision and revocation side effect locally. Preserve the existing sandbox regression suite.
