# FR-01 — Create the staging environment

**Priority and source:** First fully remaining item in the approved Pusher implementation plan.

## Baseline and acceptance

The repo already defines a Caddy console and a private backend in Compose, with production mode and no offline access. Compose currently reads `.env` for the backend regardless of which file supplies its interpolation values. Operators need a staging launch that uses a separate file for both and checks the resolved configuration before starting containers.

The launch must reject invalid hostnames, equal staging and production references, mismatches across the Auth URL, JWKS URL and pooler username, and a DSN without hostname-verified TLS. An existing domain's staging subdomain or a provider-assigned hostname is valid. Only the matching public settings may reach the console build. Validation must never print rendered configuration, credentials or Compose diagnostics that might include them.

## Implementation

1. Keep the existing Compose default and allow the preflight to select the private backend environment file. Implement the preflight under `supporting files/testing/verification/`. Run the same Compose project, file and environment for validation and optional startup.
2. Add synthetic tests under `supporting files/testing/unit/` for successful configuration, invalid cross-environment configuration, and refusal to start or echo sensitive diagnostics when validation fails.
3. Document the dedicated VM, DNS, staging session-pooler connection, exact Auth redirects, build evidence, hosted acceptance and image rollback in the deployment runbook.

## Verification

Run the preflight against a synthetic staging file using `docker compose config`, the focused staging unit tests, documentation integrity, the complete Python and Node suites, the frontend build and bundle gate, and Caddy validation. Run the hosted gate from the staging runbook once an authorized Linux VM, DNS name, and separate Supabase project are available. Record the reviewed revision, image digests and observed results in the local result file.
