# Pusher production readiness

The master is the four-issue production readiness report in the conversation. The accepted plan uses PostgreSQL coordination and a dedicated Linux staging stack.

| Order | Implementation prompt | Verification |
| --- | --- | --- |
| PRD-01 | [Running Big Loads & Scaling Beyond One Server](PRD-01-distributed-capacity.md) | [Local checks and open distributed work](PRD-01-result.md) |
| PRD-02 | [Testing Against a Real PostgreSQL & Hosted Supabase](PRD-02-postgres-supabase.md) | [Native database passed, hosted pending](PRD-02-result.md) |
| PRD-03 | [Automatic Database Cleanup, Admin Retry & Server Alerts](PRD-03-operations.md) | [Local operations passed, hosted pending](PRD-03-result.md) |
| PRD-04 | [Heavy 2,000+ VU Benchmarks, Staging Deploy & Launch Drills](PRD-04-staging-release.md) | [Local benchmark and restore, staging pending](PRD-04-result.md) |

Save implementation prompts before editing and verification evidence after running checks. Mark infrastructure-dependent acceptance separately from local and CI checks.

[Deployment and recovery runbook](../../verification/deployment-and-recovery.md)

## Fully remaining follow-up

| Order | Issue | Current record |
| --- | --- | --- |
| FR-01 | [Create the staging environment](FR-01-staging.md) | [Preflight verified, hosted acceptance blocked](FR-01-result.md) |
| FR-02 | Multi-server coordination | [Staging acceptance dependency](FR-02-result.md) |
| FR-03 | Shared website and application data | [Source audit and proposed sharing contract](FR-03-result.md) |
| FR-04 | [External uptime and browser error reporting](FR-04-monitoring.md) | [Implementation verified locally](FR-04-result.md) |
| FR-05 | Hosted previews | [Hosting dependency](FR-05-result.md) |

[Partially complete work and verification](PARTIAL-ACCEPTANCE.md)
