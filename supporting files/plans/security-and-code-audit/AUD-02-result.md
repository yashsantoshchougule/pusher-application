# AUD-02 Guard state writes race with issuance and revocation

**Status:** Resolved in local regression tests.

Issuance now checks the active Guard inside the existing quota transaction and reserves a 128-bit random ID without silently reusing one. The verification and clear paths update only the current Guard. Verification checks current expiry, the bound host, and the permanent registry. Sandbox changes cannot replace a live Guard. Revocation records the tombstone before clearing state.

- Plan: [AUD-02](AUD-02-guard-state.md). Master: [audit](00-master-audit.md).
- The Part 1 and Part 3 suites passed 15 tests, including a concurrent issuance check and stale verification and revocation checks.
- The PostgreSQL call path was checked with its repository fixture. PGlite also executed the repository's ID reservation and conditional write SQL. Concurrent database verification covered SQLite.
