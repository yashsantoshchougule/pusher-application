# PRD-03 — Automatic Database Cleanup, Admin Retry & Server Alerts

## Implementation prompt

Schedule bounded PostgreSQL cleanup under a transaction lock. Clear expired active Guard state while preserving permanent revocations and current Guard ownership. Purge archived runs and old generation logs at 30 days, replayed DLQ rows at 30 days, and dead rows at 90 days. Keep account deletion markers until the deployment supplies a verified maximum accepted token lifetime and deletion-age evidence.

Use an admin-only, verified MFA session for DLQ listing and one-entry retry. Return sanitized metadata only. Run scheduled and manual retries with the same transaction, row claims and idempotent insert. Keep purged accounts from being recreated. Add a retry panel to Profile only for eligible operators.

Report redacted exceptions and deduplicated RAM, 5xx and pool alerts. Use a configured HTTPS webhook and local structured logging. Verify with a local synthetic receiver and database fixtures. Staging delivery must be confirmed separately.
