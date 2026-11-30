# PRD-02 — Testing Against a Real PostgreSQL & Hosted Supabase

## Implementation prompt

Extend the existing PGlite migration, role and Guard checks to discover the migration pairs on disk. Cover migration 005's profile contact address, 006's browser simulation, 007's latency policy and future paired migrations. Roll back and reapply revisions after 004 in the fixture.

Add a disposable PostgreSQL CI service using the real asyncpg pool and migration entry point. Cover fresh schema, data upgrade from 004, simultaneous migration calls, role privilege and RLS checks, owner-scoped reads, and rollback and reapply of the newest version. Refuse native verification if the configured DSN points outside the dedicated loopback test database. Keep hosted Supabase TLS, role, backup and live-token checks in staging.
