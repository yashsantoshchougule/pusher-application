# AUD-15 Runtime sandbox scope and probe deadlines are too broad

**Status:** Resolved in local verification.

The worker transport enforces the verified origin for live and sandbox requests. Built-in sandbox requests are restricted to the built-in handlers, including after journey templates render. Malformed targets return controlled errors. Metadata, ownership, and edge probes have a total deadline.

- Plan: [AUD-15](AUD-15-sandbox-and-probe-boundaries.md). Master: [audit](00-master-audit.md).
- The new tests check rejection before network dispatch, malformed URLs, and capacity release after a timed-out verification. The Part 3 and Part 4 test run passed 23 tests after the scope fix.
