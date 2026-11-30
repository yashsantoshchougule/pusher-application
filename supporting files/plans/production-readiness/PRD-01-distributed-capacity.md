# PRD-01 — Running Big Loads & Scaling Beyond One Server

## Implementation prompt

The current Docker backend inherits the daemon's descriptor limit. The API, run registry, dry-run registry, and WebSocket subscriptions share one coordinator. Guard revocation commits first, then signals an in-process hook.

1. Configure a soft and hard descriptor limit of 65,536 for every service hosting API or load work. Verify Compose interpolation with synthetic values and check the actual process limits in Linux. Keep the 70% reserve and existing worker budgets.
2. Add a PostgreSQL coordination migration with a backend-only registry, bounded admission tickets, and owner leases. Reserve node VUs and RAM in a transaction, admit the oldest fitting request, and time out after five seconds. Transfer runtime inputs in memory through mutually authenticated private worker connections.
3. Resolve load status, stop, dry-run cancellation and WebSocket reconnect from the owner lease. Preserve current API contracts, Origin, JWT and Guard validation. Keep telemetry off the database, with bounded reconnect history. Keep a local single-node path.
4. Persist cancellation and reconcile it outside the request path. Contain partitioned workers through expiring leases, fence stale persistence, and coordinate account deletion and rate limits. Verify that database-side Guard revocation can be observed by the running coordinator even without its local stop hook.
5. Test effective descriptor settings, simultaneous and duplicate starts, multi-replica routing, stop timing, Guard revocation, lease expiry, quota, deletion and tenant isolation. Drain work before topology rollback and verify paired SQL on disposable PostgreSQL.

The full release gate is two API replicas, two coordinators, and real PostgreSQL in dedicated staging. A Compose or unit result alone cannot establish distributed correctness.
