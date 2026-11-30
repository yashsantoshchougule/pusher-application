# PC-01 — Hosted database

**Status:** Read-only verifier implemented and passed on disposable PostgreSQL 17. Hosted acceptance remains blocked.

The staging preflight now has `--check-database` for a TLS-verified pooler connection. It compares the exact migration ledger against the checkout and verifies row-level security and effective client-role privileges on the application tables. The connection inspects metadata in a read-only transaction.

The disposable test passed for all eight recorded versions, a differing migration ledger, disabled RLS, a column grant to `authenticated`, a table grant to `PUBLIC`, and a clean recheck after correction. All 11 staging preflight tests and documentation integrity passed. The connected account shows no dedicated Pusher staging project, and `.env.staging.local` is absent. A live pooler check and two-account API isolation remain open.
