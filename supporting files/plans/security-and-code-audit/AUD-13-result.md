# AUD-13 Account deletion and data export are incomplete

**Status:** Resolved in local verification.

Export follows the owner-scoped cursor over every retained run. Cloud account deletion blocks further operator work while pending, drains the operator's in-flight work, then requests provider deletion. A confirmed provider failure preserves the profile and permits a retry. An uncertain provider outcome retains the pending marker and blocks stale-token activity. Once identity deletion succeeds, the application deletes the profile and queued writes in one transaction and retains the hashed marker and burned Guard registry.

- Plan: [AUD-13](AUD-13-account-lifecycle.md). Master: [audit](00-master-audit.md).
- The full Python suite passed 43 tests. The profile fixture exported 101 unique rows, checked retry behavior for provider failure and uncertainty, verified queue cleanup, and rejected an old token after deletion.
- The PostgreSQL engine executed migration 003 and its rollback and checked effective role privileges. The Supabase provider response and same-process work registry were verified locally.
