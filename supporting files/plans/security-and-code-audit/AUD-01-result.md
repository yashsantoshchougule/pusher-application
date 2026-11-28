# AUD-01 Public database grants can bypass application controls

**Status:** Resolved in local verification.

Migration 002 limits access to the application database owner and enables row security on the internal revocation, queue, and ledger tables. The down migration reverses the additional RLS flags and preserves revoked client permissions. This makes rollback safe across environments with different prior grants.

- Plan: [AUD-01](AUD-01-database-access.md). Master: [audit](00-master-audit.md).
- `node "supporting files/testing/verification/check_database_access.mjs"` passed on PGlite 0.6.0 with representative Supabase roles. It checked effective privileges before and after migration, owner access, unrelated tables, and rollback.
- The Part 1 Python unit suite passed all nine tests. Documentation integrity passed.
- The embedded PostgreSQL engine verified SQL locally. Hosted Supabase project grants and ingress were outside this check.
