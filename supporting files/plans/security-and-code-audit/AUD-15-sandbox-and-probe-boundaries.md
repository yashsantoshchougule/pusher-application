# AUD-15 Runtime sandbox scope and probe deadlines are too broad

**Priority:** Must fix, discovered during end-to-end review of [the master audit](00-master-audit.md).

## Implementation prompt

1. Apply origin pinning to both sandbox and live worker requests. When the destination is the local control plane, permit only its existing sandbox handlers.
2. Return a controlled destination error on malformed URLs and require normal IP syntax, including the documented mapped-address restriction.
3. Add wall-clock deadlines for target metadata, ownership, and edge probes. Keep per-read and byte limits in place.
4. Use inert synthetic requests and stubs to confirm off-scope sandbox destinations are rejected before dispatch, malformed inputs are handled at the policy boundary, and slow probe work releases admission slots.
