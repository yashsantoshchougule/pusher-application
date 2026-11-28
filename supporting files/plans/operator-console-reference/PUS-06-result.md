# PUS-06 — Guard revocation and project detection lack reference detail

Must Fix. [Master](MASTER.md) · [Implementation prompt](PUS-06-guard-status.md).

The new lifecycle assertion failed against the baseline because a later status request returned a null revoked ID. The existing owner-and-Guard conditional clear now saves the ID alongside its reason. The UI shows the expiry or revocation reason and uses the current destination check to identify detected project names. Older inactive records can display the saved reason even when their revoked ID predates this field.

The target unit suite passed all 8 tests, including a separate request and unrelated operator. The PGlite verification passed the migration, rollback, and conditional owner/Guard checks. Hosted rollout remains unverified.

Result — Resolved in the application.
