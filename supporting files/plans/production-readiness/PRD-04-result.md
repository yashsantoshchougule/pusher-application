# PRD-04 verification

The Linux backend image ran in a container with external networking disabled. The fixture bound to loopback and used a fixed synthetic route, four spawned worker processes, and a disposable run database.

| Measurement | Value |
| --- | --- |
| Sustained virtual users | 2,000 for 30.63 seconds |
| Peak in-flight requests observed at the fixture | 2,000 |
| Engine requests | 139,594 |
| Recorded request error rate | 0% |
| Request latency P95 | 780 ms |
| Peak worker RAM | 275.2 MB |
| Peak sampled coordinator loop lag | 607.5 ms |
| Reported Stop time | 159.48 ms |
| Container soft and hard descriptor limits | 65,536 |

Loop lag peaked above 500 ms but did not stay there long enough to trigger the starvation stop. These results establish synthetic engine capacity on this host. Staging console capacity, HTTPS/WSS, live auth, alert delivery, restore, rollback and release tags still need hosted evidence. The owner confirmed there is no dedicated staging environment yet.

The local backup and restore rehearsal moved synthetic PostgreSQL data to a separate disposable database. All eight migration ledger entries, the test profile, and the permanent Guard revocation matched after an 828 ms dump-and-restore. Both Docker images built, and Caddy validated the combined configuration and adapted the split upstream and static asset routes. The console image copies only frontend build sources and public assets.

## Release evidence still required

- Dedicated Linux staging host, staging hostname and separate Supabase project.
- Immutable staging image digests and verified migration ledger.
- HTTPS/WSS, two synthetic account journeys, pooler TLS, role isolation and end-to-end alert delivery.
- Concurrent app-user measurements under the approved staging workload.
- Separate staging project restore with observed recovery time and data age, credential rotation, DNS failover, and image rollback.
- Owner review before the release candidate and stable tags.
