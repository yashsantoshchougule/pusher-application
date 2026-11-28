# AUD-07 HTTP and journey payload limits fail at the wrong boundary

**Status:** Resolved in local verification.

The API now bounds request bodies as it reads them. Validation response messages exclude submitted inputs. Journey templates and rendered payloads share a 4 KiB cap and transport-controlled headers cannot be overridden. Ownership and name probes request identity encoding and reject encoded bodies. The load reader caps streamed wire bytes and only captures identity-encoded bodies.

- Plan: [AUD-07](AUD-07-payload-boundaries.md). Master: [audit](00-master-audit.md).
- Parts 3 and 4 passed 18 tests. The regression sent declared-length and streamed synthetic request bodies and checked that invalid input did not appear in the response. The existing loopback tests verified the response ceiling and capture contracts.
- Targets that force compression still produce bounded wire-byte metrics. Journey JSON extraction requires an identity-encoded response.
