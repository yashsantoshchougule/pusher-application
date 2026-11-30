# PRD-02 verification

The PGlite verifier discovered eight paired migrations and passed checks for the newer fields, role privileges, RLS, rollback, reapply, and Guard ownership. The native asyncpg test passed twice against fresh disposable PostgreSQL 17 containers after Docker Desktop started. It covered upgrade from 004, parallel startup, role denial, retention, DLQ retry, and the final run lease migration. CI now runs the native test with a disposable PostgreSQL service.

The owner confirmed a dedicated staging environment does not exist. Hosted Supabase pooler TLS, live account tokens, hosted RLS and backup checks remain open.
