# Rolling load-test quota

Keep the current three-Guard rolling quota, including its device binding and shared-device protection. Add a separate account quota of five admitted load-test starts in a rolling 86,400-second window. Dashboard and API Builder load runs share this quota. API Builder dry runs remain a separate validation operation.

Record starts before starting the engine, after validating the target, run settings, and available capacity. Store usage separately from reports so archive, failed persistence, emergency stop, and restart cannot restore a slot. A start admitted before an engine startup failure also consumes a slot. Seed recent usage from existing reports when upgrading.

Use an immediate transaction in the PC database and a transaction under the existing PostgreSQL account lock for hosted execution. Give denied requests HTTP 429 and the earliest retry time. Verify concurrency, account isolation, window expiry, report archival, and migration permissions.

The desktop installation uses its own database. Separate PC installations have separate quota records. Hosted app instances share quota records through PostgreSQL.
