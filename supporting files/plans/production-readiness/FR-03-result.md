# FR-03 — Shared website and application data

**Status:** The source snapshot passed SQLite integrity checks. The destination rehearsal and cutover remain open.

A disposable copy of the website's database contained six profiles, four traffic profiles, two journey steps, one journey setting and twenty historical runs. Two profiles had a Supabase-prefixed UUID, and those profiles matched two traffic profiles and twelve runs. Neither journey step had a Supabase owner. The audit recorded counts only and discarded the copy. Destination ownership still needs to be verified against the Auth account list before importing these candidates.

## Proposed sharing contract

- Use the web application's PostgreSQL-backed, authenticated API as the shared data source for operator profiles, traffic settings, redacted journey settings and run history. Keep individual ownership keyed by the Supabase subject. Require verified Auth ownership before importing any row and report conflicts for review without overwriting destination rows.
- Keep legacy or offline rows out of the hosted copy until an owner mapping has been explicitly verified. Do not import website password hashes, active Guard secrets, journey credentials, or raw target queries. Preserve revocation protections and require verification for any Guard used after cutover.
- Rehearse against a disposable destination using a fresh source snapshot and a verified owner allowlist. Validate counts, duplicate handling, report completeness, and cross-account denial. Both applications must pass read/write acceptance on the shared API before the website stops writing to SQLite.
