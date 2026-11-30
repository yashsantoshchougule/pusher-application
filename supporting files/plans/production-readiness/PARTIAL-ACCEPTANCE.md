# Partially complete work

The order follows the web application audit. The implementation and evidence records stay in this folder. Independent verification can proceed when a hosted prerequisite blocks an earlier item.

| ID | Item | Evidence and next gate |
| --- | --- | --- |
| PC-01 | Hosted database | [Task](PC-01-hosted-database.md) and [read-only verifier result](PC-01-result.md). Live pooler and two-account isolation need a dedicated Pusher staging project. |
| PC-02 | Sign-in, recovery and Profile | Local account and profile coverage exists. Confirm real email delivery, OAuth, TOTP, sign-out, export and deletion with two synthetic staging users. [Hosted checklist](../../verification/deployment-and-recovery.md). |
| PC-03 | Verify Target and live run control | Local Guard and telemetry coverage exists. Confirm the owned staging fixture, WSS reconnect, cancellation and replica behavior. [Distributed prerequisites](FR-02-result.md). |
| PC-04 | Concurrent operators | A one-host engine fixture already passed 2,000 virtual users. Measure authenticated console concurrency separately in staging with the approved workload and capture API latency, WebSocket reconnects, database usage and error rates. [Engine evidence](PRD-04-result.md). |
| PC-05 | Operations alerts and readiness | [Task](PC-05-readiness.md) and [worker readiness result](PC-05-result.md). Hosted alerts need a staging receiver. |
| PC-06 | Database cleanup | Maintenance and failed-write retries have native coverage. Keep deletion markers until the effective hosted token lifetime, refresh and deletion invalidation, and allowed clock skew are verified. [Maintenance evidence](PRD-03-result.md). |
| PC-07 | Backup, recovery and rollback | Local snapshot restore passed. Configure hosted backups, verify a restore to an isolated project, and record elapsed time, last restored record age, rotation, failover and rollback. [Recovery runbook](../../verification/deployment-and-recovery.md). |
| PC-08 | UI and workflow parity | The latest offline console smoke passed the three-step journey, saved timeline, and PDF and JSON exports. The full desktop and mobile visual matrix remains open. [Workflow evidence](../remaining-operator-parity/README.md). |
| PC-09 | Terms and privacy | The Terms route is linked from signup. Final privacy wording needs the actual hosted provider, retention, backup and account-deletion behavior verified. |
| PC-10 | International PDF names | [Task](PC-10-pdf-names.md) and [verified Windows and Linux result](PC-10-result.md). |
| PC-11 | Release | Local builds and test gates exist. A reviewed revision, staging evidence, immutable image digests and owner release tagging remain necessary. [Release checklist](PRD-04-result.md). |

The latest local gate passed 105 Python tests. The native database fixture skipped in the default run and passed independently on PostgreSQL 17. All 17 frontend checks, the production bundle gate and the Linux backend build passed.
