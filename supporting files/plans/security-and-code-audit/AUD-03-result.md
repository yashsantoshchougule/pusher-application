# AUD-03 Guard device binding is inconsistent

**Status:** Resolved in local verification.

Production Guard operations require a valid device ID. The shared destination check covers load start, dry run, and edge probe. An omitted device is rejected before dispatch. A genuine mismatch triggers the existing permanent revocation path.

- Plan: [AUD-03](AUD-03-device-binding.md). Master: [audit](00-master-audit.md).
- Parts 3 and 4 passed 15 tests. The new production-configuration test covered omitted, matching, and foreign device IDs with a stubbed revocation hook.
- The device ID is a client fingerprint. It does not provide hardware attestation.
