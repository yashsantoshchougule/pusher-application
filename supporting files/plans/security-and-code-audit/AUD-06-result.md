# AUD-06 Target probes and dry runs lack shared admission bounds

**Status:** Resolved in local verification.

Target probe endpoints share per-operator and host rate and concurrency limits. An unverified target gets a hostname label locally. HTML metadata reads require the verified origin and no redirect. Dry runs enforce one slot per operator and eight per process, and release their slot at teardown.

- Plan: [AUD-06](AUD-06-probe-and-dry-run-admission.md). Master: [audit](00-master-audit.md).
- Parts 3 and 4 passed 17 tests. The new tests check the unverified route's no-dispatch behavior and owner and process admission bounds.
- The limits apply per control-plane process. Cross-node coordination is a separate deployment concern.
