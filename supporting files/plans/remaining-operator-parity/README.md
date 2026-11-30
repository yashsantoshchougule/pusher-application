# Remaining Pusher operator parity

The master is the nine-workflow comparison in this chat. The website reference is the sibling Pusher checkout at `59c0419`. Work proceeds in operator order. Each prompt and acceptance result lives here.

| Issue | Implementation prompt | Acceptance result |
| --- | --- | --- |
| RP-01 | [Sign-in, sign-up, and recovery](RP-01-auth.md) | [Resolved locally](RP-01-result.md) |
| RP-02 | [Workspace shell](RP-02-workspace.md) | [Resolved locally](RP-02-result.md) |
| RP-03 | [Dashboard and live run](RP-03-dashboard.md) | [Resolved locally](RP-03-result.md) |
| RP-04 | [Verify Target](RP-04-target.md) | [Resolved locally](RP-04-result.md) |
| RP-05 | [Traffic Setup](RP-05-traffic.md) | [Resolved locally](RP-05-result.md) |
| RP-06 | [API Builder](RP-06-api-builder.md) | [Resolved locally](RP-06-result.md) |
| RP-07 | [Test History](RP-07-history.md) | [Resolved locally](RP-07-result.md) |
| RP-08 | [Reports and exports](RP-08-reports.md) | [Resolved locally](RP-08-result.md) |
| RP-09 | [Profile](RP-09-profile.md) | [Resolved locally](RP-09-result.md) |

## Final verification

- `.venv/Scripts/python.exe "supporting files/testing/unit/verify_docs_integrity.py"` passed.
- `.venv/Scripts/python.exe -m pytest -q "supporting files/testing" -p no:cacheprovider` passed 62 tests. FastAPI TestClient emitted its existing dependency deprecation warning.
- `node --test "supporting files/testing/unit/test_console.mjs"` passed 14 tests.
- `npm --prefix frontend run build` and `node "supporting files/testing/verification/check_bundle_size.mjs"` passed. The largest JavaScript chunk was 230.49 kB.
- `node "supporting files/testing/verification/smoke_operator_console.mjs"` passed with a disposable loopback run. It checked contact email persistence, sandbox verification and diagnostics, step results, dashboard scorecard, saved report, and JSON/PDF exports.
- React static rendering checks passed for Sign Up, Log In, the probe field and the detailed failure report. The local browser integration was unavailable for this chat. The two-page PDF fixture was rendered and inspected.

Hosted authentication callbacks, hosted PostgreSQL migration 005, and production-scale concurrency require staging verification. The unchanged hosted connection details are in [Shared Auth and database status](../operator-workflow-parity/shared-auth-connection.md).
