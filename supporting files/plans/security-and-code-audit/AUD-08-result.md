# AUD-08 Run shutdown and admission can release capacity early

**Status:** Resolved in local verification.

One finalization task now owns worker drain and persistence. An emergency-stop response follows worker cancellation independently from report persistence. The owner's reservations stay in place during cleanup. Partial startup requests finalization, and application shutdown drains runs before closing the database pool.

- Plan: [AUD-08](AUD-08-run-shutdown.md). Master: [audit](00-master-audit.md).
- Twelve Part 4 tests passed. A delayed database fixture verified stop latency and replacement admission. Existing loopback tests exercised trip handling, fast stop, and persistence failure.
- A follow-up loopback test started two real Windows worker processes and verified they stopped and were reaped.
- Stop timing is measured on the local fixture. Host scheduling can leave a run in STOPPING beyond the response deadline.
