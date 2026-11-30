# PC-01 — Hosted database

**Source and priority:** First partially complete item in the Pusher project audit.

The repo has a PostgreSQL pooler and eight paired migrations. Disposable PostgreSQL already verified upgrading, role restrictions and the lease migration. The connected Supabase account currently shows no Pusher staging project, and the workspace has no staging environment file.

Extend the existing staging preflight with an opt-in read-only database check. Run it only after project and TLS validation passes. Use the application's TLS handling and the same migration discovery as production, then compare the exact migration ledger and inspect row-level security and browser-role privileges. Report only fixed checks and application table names. Keep writes and migrations outside the verification command.

Prove successful verification, schema drift and privilege drift against a disposable PostgreSQL instance. Hosted acceptance requires a dedicated Pusher staging project and two verified staging operators. The operators must each see their own run and receive 404 for the other's report through the normal application API.
