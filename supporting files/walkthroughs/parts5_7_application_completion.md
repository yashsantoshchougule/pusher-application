# Pusher application completion walkthrough

## Run reports

The reports API uses the audited PostgreSQL and SQLite repositories. Owner and active-row filters apply to history, comparison, report reads, clone data, and archive writes. History uses a cursor and a response budget below 25 KB. The vector PDF and JSON exports use the same projected report model as the console. Capacity guidance identifies the best observed interval within both configured thresholds.

## Operator console

The React app opens at the sign-in gate and lazy-loads Dashboard, Verify Target, Traffic Setup, API Builder, Test History, Reports, and Operator Profile. The local launcher proxies REST and WebSocket traffic on one origin. Device binding, ownership, and traffic limits are enforced by the backend.

Supabase code paths support email sign-in, signup, Google and GitHub OAuth, MFA, recovery, and sign-out. The sandbox preset supplies its synthetic runtime values to the open tab. Its saved copy excludes request bodies and queries.

## Local verification

- Backend pytest suite: 51 tests passed. The sole warning came from Starlette's deprecated HTTPX TestClient adapter.
- Node frontend tests: 5 passed. Vite emitted 17 JavaScript chunks, with the largest at 230.49 kB. The five required palette colors were present.
- Live browser check: continued offline, verified the built-in target, saved a one-user configuration, ran the three-step dry run, completed one load run, and opened Reports, Test History, and Operator Profile. Report navigation fit at 390 px and 1,280 px.
- The generated PDF opened as a single A4 page. The rendered chart, scorecard, and endpoint table were visually checked. Poppler reported two fallback font warnings.
- Compose rendered with the sample settings and Caddy validated its configuration. Python and npm dependency audits reported zero known vulnerabilities. Documentation integrity passed.

## Release verification

The [deployment and recovery runbook](../verification/deployment-and-recovery.md) covers production settings, rollout, and restore drills. The local Docker engine was unavailable for image builds. Cloud authentication, hosted TLS, staging load calibration, and database recovery require a configured staging environment.
