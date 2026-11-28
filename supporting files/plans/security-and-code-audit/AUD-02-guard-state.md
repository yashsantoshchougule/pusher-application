# AUD-02 Guard state writes race with issuance and revocation

**Priority:** Must fix, second in [the master audit](00-master-audit.md).

## Diagnosis

The route checks kill-first before entering the repository transaction. Two requests can both read an empty record and each return its own Guard. Verification later writes fields from an earlier snapshot. Revocation has the same stale-snapshot risk. PostgreSQL owner and device locks protect quota counts, and SQLite uses a write transaction. Both can enforce the missing condition inside their current transactions. The original identifier format exposes only 65,536 random values, and the issued-ID insert silently suppresses conflicts.

## Implementation prompt

1. Enforce the active Guard condition inside the issuance transaction. Keep the existing internal explicit-supersession input, and require its Guard to match current state before replacement.
2. Expand random identifiers and preserve compatibility with existing IDs. Reject issued-ID conflicts atomically.
3. Replace broad snapshot writes on verification, expiry, and revocation with conditional updates scoped to the current Guard. Keep project-name edits independent. Record tombstones before clearing state.
4. Keep sandbox verification isolated and prevent concurrent sandbox state writes from replacing a live Guard.
5. Cover concurrent SQLite issuance and stale state updates with synthetic data. Verify the PostgreSQL query branches, run existing Guard and persistence suites, and record remaining deployment verification gaps.
