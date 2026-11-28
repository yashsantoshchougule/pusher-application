# PUS-06 — Guard revocation and project detection lack reference detail

Must Fix. Master [Operator console issues](MASTER.md).

The expiry and manual-revocation paths clear the current ID, persist a reason, and keep the revoked ID in the current request's target store. The next status request reconstructs state from the database, so the prior ID disappears. Persist the ID in the existing owner-and-current-Guard conditional clear statement. Apply a paired PostgreSQL migration and a compatible SQLite startup upgrade. Leave legacy IDs nullable where the owner-specific cleared ID was never recorded. Show the durable ID and a readable reason when the relevant Guard is blocked. Reuse the URL check and sandbox information to mark project names as detected until the operator edits the value.

Verify a fresh status request after a kill, an unrelated operator's status, and the PostgreSQL clear predicate and migration rollback. Run the target tests and offline smoke. Reverting the code and rolling back the migration removes the display-only column while preserving the tombstones.
