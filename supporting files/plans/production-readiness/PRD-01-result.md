# PRD-01 verification

Compose resolves the backend soft and hard descriptor limits to 65,536 with synthetic deployment settings. Production now batches lookups of active Guard revocations from PostgreSQL and stops matching runs and dry runs. If a lookup fails, affected work stops because Guard validity cannot be confirmed. The existing in-process Guard signal remains the immediate path.

After starting Docker Desktop, the Linux container confirmed descriptor limits of 65,536. PostgreSQL migration 008 adds one live load lease per account, durable Stop requests, and guards against stale report writes. Workers check a local lease deadline before dispatch, including in spawned processes. The native test verifies one winner during simultaneous claims, cancellation and stale report rejection.

The Compose verification override routes the console through one separate private load coordinator. Automatic assignment to multiple load nodes, cross-node WebSocket relay, shared rate limits, and the full distributed request-drain test remain open. Keep the baseline deployment for release until those checks pass.
