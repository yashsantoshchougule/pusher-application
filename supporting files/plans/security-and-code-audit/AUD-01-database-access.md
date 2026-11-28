# AUD-01 Public database grants can bypass application controls

**Priority:** Must fix, first in [the master audit](00-master-audit.md).

## Investigation

Migration 001 creates application tables in the default schema. FastAPI uses a direct, privileged pool connection and scopes repository operations itself. The Supabase browser SDK only needs the Auth API. Supabase projects can grant direct access to new objects by default. The current owner policies still authorize operator rows through those grants, and three internal tables have no RLS. The application requires the database write path to preserve its verification, quota, and credential handling rules.

## Implementation prompt

1. Add a paired migration covering every application table, migration ledger, and app-owned sequence. Revoke application-object privileges from PUBLIC and from Supabase client roles where present. Keep the application database owner operational.
2. Enable RLS with no public policy on the internal tombstone, queue, and ledger. Keep changes confined to objects owned by this application. Make rollback reverse incremental RLS while retaining withdrawn public access. Document that security decision in the down migration.
3. Verify the migration chain and rollback against a disposable PostgreSQL engine where available. Inspect effective client grants and row-security flags through database catalogs. Confirm unrelated tables and the backend owner remain operational.
4. Run the relevant persistence tests and documentation integrity gate. Record what was executed, and qualify Supabase-specific evidence separately from local PostgreSQL evidence.
