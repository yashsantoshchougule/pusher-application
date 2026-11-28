# AUD-12 Migration startup can run the same version concurrently

**Status:** Resolved in local verification.

A transaction-scoped PostgreSQL lock now guards ledger creation, reads, migration SQL and rollback. Rollbacks must run newest first. Pool cleanup remains reachable when startup fails after opening the pool.

- Plan: [AUD-12](AUD-12-migration-lock.md). Master: [audit](00-master-audit.md).
- Seventeen Parts 1–2 tests passed. The fixture checks lock ordering, retry behavior and rollback order. PGlite independently ran the migration SQL and rollback.
- Separate hosted connections contending on the migration lock were outside local verification.
