# AUD-10 Journey execution miscounts failed and interrupted steps

**Status:** Resolved in local verification.

Dry runs and workers share response evaluation. An expected status can be asserted successfully, while the safety breakers still see the actual HTTP status. Missing JSON keys fail the step, required transient inputs are enforced, and only complete journeys count. Both execution paths resolve step paths from the verified origin.

- Plan: [AUD-10](AUD-10-journey-results.md). Master: [audit](00-master-audit.md).
- Fourteen Part 4 tests passed. Cases covered negative HTTP assertions, missing extraction, missing runtime values, and an interrupted two-step journey.
