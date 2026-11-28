# AUD-12 Migration startup can run the same version concurrently

**Priority:** Must fix, twelfth in [the master audit](00-master-audit.md).

## Implementation prompt

1. Acquire a dedicated PostgreSQL transaction-level advisory lock before creating or reading the ledger. Keep applying migrations and updating the ledger inside that transaction.
2. Use the same lock for rollback and require reverse order. Leave pool teardown reachable if startup fails while migrating.
3. Verify ordering and idempotency in the repository fixture, execute the migration SQL in the local PostgreSQL engine, and distinguish that evidence from hosted concurrent connections.
