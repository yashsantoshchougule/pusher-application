# AUD-06 Target probes and dry runs lack shared admission bounds

**Priority:** Must fix, sixth in [the master audit](00-master-audit.md).

## Implementation prompt

1. Put target DNS and explicitly permitted ownership checks behind shared per-operator and process-wide rate and concurrency limits.
2. Let unverified project-name requests derive a hostname label without HTTP. Use the existing verified origin and device check for opt-in HTML metadata reads. Keep the known sandbox label.
3. Bound dry-run concurrency at the existing controller registration before any request dispatch. Return a clear capacity error when the cap is full. Keep owner isolation and release the slot on completion or cancellation.
4. Use mocks to assert dispatch decisions and capacity errors. Exercise existing loopback journey tests to confirm ordinary use.
