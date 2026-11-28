# Pusher Web Application audit

Audit date: 2026-11-27. Scope: implemented Parts 0–4 of the multi-tenant FastAPI application, SQL migrations, safety controls, and local verification gates. The assumed deployment is a shared production node with multiple operators, a same-origin ingress, and Supabase PostgreSQL. The sibling Pusher project supplied read-only context for application behavior and roadmap differences.

The baseline ran 34 passing Python tests with seven deprecation warnings. The documentation gate checked 23 files, 103 clauses, five palette tokens, and valid links. The frontend has a manifest and lockfile with no executable application entry point or frontend tests. Neither npm lockfile audit reported a vulnerability. Workspace Git history and a running PostgreSQL server were unavailable at baseline.

See [the closeout and verification record](01-verification.md) for the prompt, result, and checks for each remediated finding.

## Must fix

| ID | Finding | Evidence | Acceptance |
| --- | --- | --- | --- |
| AUD-01 | Public database grants can bypass application controls | Migration 001's owner policies and lack of explicit grants let Supabase default grants govern access to backend-owned tables. The revocation registry, failed-write queue, and migration ledger lack row security. | Remove direct public and client-role privileges from application relations and sequences. Enable default-deny row security on internal tables. Preserve backend access and verify a versioned migration and its rollback locally. |
| AUD-02 | Guard state writes race with issuance and revocation | The issuance transaction does not enforce kill-first. Handshake and kill write a complete request-local snapshot after intervening awaits. Issued identifiers use a 16-bit random space and conflicts are silently ignored. | Enforce the active-Guard invariant transactionally, make verified updates conditional on current state, scope clears to the Guard being revoked, and prevent identifier reuse. |
| AUD-03 | Guard device binding is inconsistent | Verification and kill accept an omitted ID. Load start and journey dry run do not check the device at all. | Require a bounded device ID for production Guard operations and use the existing burn and stop path for a genuine mismatch. Keep local sandbox behavior. |
| AUD-04 | JWT verification makes excessive provider calls and retains stale keys | Unknown signing key IDs cause uncoordinated forced refreshes. Empty key sets and fetch failures preserve old keys indefinitely. The main operator path bypasses the existing auth rate limiter. | Bound provider refresh and confirmation work, share concurrent refreshes, and reject stale keys after the configured TTL. |
| AUD-05 | WebSocket credentials and lifecycle need hardening | The telemetry route accepts query credentials, checks expiration only for numeric values, and has no send deadline. | Authenticate with an explicit non-query credential, normalize expiry, bound writes, and clean up stalled socket watchers. |
| AUD-06 | Target probes and dry runs lack shared admission bounds | Public-origin probes can be dispatched by repeated authenticated requests. Dry runs operate outside the active-run quotas. | Bound authenticated probe work and concurrent dry runs, and keep non-verification HTTP probes behind the verified-origin policy. |
| AUD-07 | HTTP and journey payload limits fail at the wrong boundary | Journey bodies allow 256 KiB against the 4 KiB specification. FastAPI validation can echo invalid input. Target clients can decompress before application limits run. | Enforce bounded request and response processing, redact request inputs from validation errors, and check rendered requests as well as templates. |
| AUD-08 | Run shutdown and admission can release capacity early | The manager admits a replacement when an earlier engine is stopping. Startup failures can strand partially started workers. Emergency stop waits on persistence and normal completion does not explicitly reap all child resources. | Preserve reservations until traffic has stopped, make teardown idempotent, and separate persistence delay from traffic cancellation. |
| AUD-09 | Safety and telemetry decisions disagree with policy | WAF headers are dropped on regular HTTP requests. The rolling window uses two seconds instead of five. CDN warnings ignore the minimum sample floor. RSS is collected but not used to stop a run. | Exercise the documented WAF, rolling-window, CDN and RAM rules through deterministic local checks. |
| AUD-10 | Journey execution miscounts failed and interrupted steps | Dry run and worker code apply different status and extraction rules. The worker can mark an interrupted sequence successful. | Reconcile expected status and extraction semantics and count only fully completed journeys. |
| AUD-11 | WebSocket disconnect and HTTP fallback disagree | The load engine starts a watchdog immediately by default. HTTP status reads do not renew its grace period. | Keep headless runs independent and renew monitoring through an authorized HTTP fallback after a viewer attaches. |
| AUD-12 | Migration startup can run the same version concurrently | The ledger is read outside migration transactions, with no lock shared by startup and rollback. | Serialize migration decisions and SQL with a transaction-level PostgreSQL lock. |
| AUD-13 | Account deletion and data export are incomplete | Deletion purges application data before confirming the identity-provider outcome and leaves work in flight. Export returns only the first page of runs. | Stop an operator's work as part of deletion, accurately report provider failure, and export all retained runs under the correct owner. |
| AUD-15 | Runtime sandbox scope and probe deadlines are too broad | The sandbox transport does not recheck the verified origin and application sandbox path scope on every rendered request. The HTTPX probe timeout covers inactivity rather than total operation time. | Recheck sandbox boundaries at the transport and apply total deadlines to public-origin probe work. Normalize malformed target syntax to a controlled rejection. Discovered during final verification. |

## Should fix

| ID | Finding | Evidence | Acceptance |
| --- | --- | --- | --- |
| AUD-14 | Host limits, startup mode, and logging need defensive defaults | The mode is a free-form string. Production validates wildcard CORS but accepts non-origin strings. Default Uvicorn access logs bypass application redaction. | Reject unknown modes and invalid origin configuration, and use sanitized request logging in the documented entry point. |

## Roadmap and release gates

Parts 5–7 are future roadmap work in this snapshot. Part 5 is missing the history/report routes and report generation. Part 6 is missing the authenticated application entry, views, and frontend tests. Part 7 is missing production ingress, CI, and externally verified release controls. These are visible delivery gaps. The audit tracks the already implemented parts separately from those features. A production migration or release sign-off requires a dedicated staging environment and independently verified provider settings, proxy behavior, backups, and restore evidence.

## References

- [Supabase Data API grants and row security](https://supabase.com/docs/guides/api/securing-your-api)
- [PostgreSQL row security](https://www.postgresql.org/docs/18/ddl-rowsecurity.html)
- [PostgreSQL transaction-level advisory locks](https://www.postgresql.org/docs/18/functions-admin.html)
- [Supabase JWT signing keys and rotation](https://supabase.com/docs/guides/auth/signing-keys)
- [aiohttp client reference](https://docs.aiohttp.org/en/v3.14.5/client_reference.html)
