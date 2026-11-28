# AUD-13 Account deletion and data export are incomplete

**Priority:** Must fix, thirteenth in [the master audit](00-master-audit.md).

## Implementation prompt

1. Check all owner-scoped pages during export and preserve the existing summary envelope. Cap each database page.
2. Mark cloud account deletion as pending using an irreversible digest of the operator key. Block new authenticated work while pending. Let the original holder retry the deletion endpoint while the session remains valid.
3. Quiesce active same-process operator requests, load workers and dry runs before contacting the identity provider. Leave durable application data available if identity deletion fails, report that error, and let the operator retry.
4. After provider success, remove profile-dependent data and queued writes transactionally, retain permanent Guard tombstones and the account digest, and clear recent telemetry. Use a versioned migration with equivalent SQLite test behavior.
5. Test provider failure, successful purge and old-session rejection locally, and verify export beyond one database page. Keep hosted auth changes outside the check.
