# AUD-11 WebSocket disconnect and HTTP fallback disagree

**Priority:** Must fix, eleventh in [the master audit](00-master-audit.md).

## Implementation prompt

1. Start a run's disconnect watchdog only after a same-owner WebSocket is watching. Preserve an opt-out and allow headless runs to reach their own deadline.
2. Update the watched run's monotonic contact time when an authenticated status poll arrives or the last watcher disconnects.
3. Keep a short, bounded owner-scoped terminal snapshot so polling clients can reconcile completion after worker cleanup.
4. Verify headless operation, poll keepalive, eventual disconnect stop, and terminal lookup.
