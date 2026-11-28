# PUS-10 — Reference backend behavior needs contract and environment verification

[Master](MASTER.md) · [Verification prompt](PUS-10-backend-verification.md).

| Subsystem | Reviewed behavior and evidence |
| --- | --- |
| Auth and profile | Sign-in, account recovery, Google and GitHub OAuth entry points, JWKS validation, profile persistence, data export and deletion contracts. Local fixtures exercise identity separation. Hosted credentials and provider settings are required for real sign-in verification. |
| Target | DNS readiness, project name provenance, device binding, checksum validation, revocation, expiry and owner-isolated records. Target suite and PostgreSQL verification exercise the stored Guard state. |
| Traffic and engine | Staged profiles, schedule previews, memory admission, host reservations, automatic stops and local simulation. The web application uses a 5–3,600 second duration range, a progressive Sudden Rush after warm-up, and tenant-specific quotas. The reference's 1–86,400 second range and instant Sudden Rush have different operational bounds. |
| Journeys | Ordered steps, transient inputs, local fixture reset, one-pass dry-run, stop, and server-side validation. The local smoke exercised a three-step fixture and verified reordered persistence. |
| Dashboards and reports | Live stream contract and polling fallback, sampled capacity recommendations, owned history and comparison, clone, JSON and vector PDF. The report comparison suppresses an overall verdict when setup or measurement scopes differ. |
| Edge and sandbox | Verified-target diagnostics and operator guidance are available. The web application uses Guard ownership checks and keeps sandbox execution and simulated safety stops local. The interface uses the project light and dark themes. |

| Command from the application folder | Result |
| --- | --- |
| `.venv/Scripts/python.exe -m pytest -q --basetemp "supporting files/testing/.parity-final-pytest"` | 57 passed |
| `node --test "supporting files/testing/unit/test_console.mjs"` | 7 passed |
| `node "supporting files/testing/verification/check_database_access.mjs"` | PostgreSQL privileges, owner checks, and migration rollback passed in PGlite |
| `node "supporting files/testing/verification/smoke_operator_console.mjs"` | Disposable SQLite profile and journey, bounded loopback run, history, JSON, and vector PDF passed |
| `npm --prefix frontend run build` and `node "supporting files/testing/verification/check_bundle_size.mjs"` | 17 JavaScript chunks, largest 230.49 kB |
| `.venv/Scripts/python.exe "supporting files/testing/unit/verify_docs_integrity.py"` | Passed |

Hosted verification remains blocked. The private local PostgreSQL connection is empty. The previously supplied publishable key configures Auth and cannot establish a SQL session. See [Supabase verification](../supabase-integration/SUP-02-result.md).

Chrome verified that all seven operator screens opened and that the menu linked to Verify Target. A five-second, one-VU loopback run completed through the UI and populated the dashboard and scorecard. The screenshots and the live reference guided the wide-layout correction documented in [PUS-11](PUS-11-result.md).
