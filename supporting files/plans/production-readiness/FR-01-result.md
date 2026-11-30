# FR-01 — Create the staging environment

**Status:** The staging preflight is implemented and verified against synthetic configuration. Hosted acceptance is blocked on an authorized Linux VM, DNS hostname, and a separate Supabase staging project.

Compose now supports selecting the staging environment file for the backend as well as for configuration interpolation. The preflight checks the effective Compose model, enforces separate project references and the TLS-verified session pooler, and prevents startup when validation fails. The staging runbook covers a managed hostname or an existing domain and explains how to keep credentials on the staging host.

## Local evidence

- Real Compose configuration passed using a synthetic provider-style hostname and project. The same command with equal staging and production references and `--up` returned exit 1 before starting containers.
- Caddy validated the current Caddyfile inside the existing local image with networking disabled.
- Documentation integrity passed. The Python suite passed 102 tests and skipped the native database fixture on the default run. That fixture passed separately against a fresh disposable PostgreSQL 17 container. All 17 Node tests, the Vite build, and the bundle gate passed. The largest JavaScript chunk was 230.49 kB.

## Hosted evidence still required

Record the host and project references, reviewed revision, image digests, migration ledger, HTTPS/WSS checks, login and recovery checks, two-account isolation, and the small owned-target operator smoke from the runbook after staging access is available.
