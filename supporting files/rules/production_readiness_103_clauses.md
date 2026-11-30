# Production Readiness Clauses: Complete 103-Point Verification Matrix

**Source Reference:** [`103-things-before-shipping-to-production.pdf`](../103-things-before-shipping-to-production.pdf) (*103 Things Developers Should Know Before Shipping to Production*, Vikas Yadav / vikasbuilds.com)  
**Target System:** Pusher Cloud Multi-Tenant Web Application (`C:\yash\projects\pusher web application`)

> **Scope & YAGNI Rule:** Every single item `#1` through `#103` from the source guide is mapped below.
> * **`MANDATORY`**: Enforced directly in Pusher Web Application architecture & CI gates.
> * **`APP-ONLY`**: Adapted specifically for an authenticated web application (rejecting brochure/website marketing bloat).
> * **`CONDITIONAL / N/A (YAGNI)`**: Explicitly excluded from core builds unless that module (e.g., paid Stripe billing or LLM features) is intentionally added later—preventing unneeded bloat.

---

## Section 1 — Database & Data Management (`#1`–`#14`)

| # | Problem / Check | Status | Pusher Web Application Clause |
| :---: | :--- | :--- | :--- |
| **1** | **Indexes** | `MANDATORY` | Maintain composite indexes on `(user_id, created_at DESC, run_id DESC)` on `test_runs`, plus `(user_id, expires_at)` / `(guard_id)` on guard & revocation tables. |
| **2** | **N+1 Queries** | `MANDATORY` | Fetch run summaries, scorecards, and latest telemetry in single batched SQL queries (`report_service.py`); never loop per-run queries during pagination or comparisons. |
| **3** | **Connection Pooling** | `MANDATORY` | Use bounded async PostgreSQL connection pooling (Supabase Transaction/Session pooler + `asyncpg` min/max pool limits) and recycle idle connections cleanly. |
| **4** | **Migrations** | `MANDATORY` | Track all PostgreSQL table/index additions via versioned migration scripts (`migrations/`); prohibit manual schema edits in staging/production dashboards. |
| **5** | **Migration Rollbacks** | `MANDATORY` | Pair every forward migration with a tested `down` rollback SQL script before deployment. |
| **6** | **Backups** | `MANDATORY` | Enable automated daily Supabase PITR/backups stored outside the app container filesystem. |
| **7** | **Testing a Restore** | `MANDATORY` | Periodically verify backup restores onto a staging database to prove integrity before incidents occur. |
| **8** | **Transactions** | `MANDATORY` | Wrap multi-table state changes (e.g., guard generation quota log + active target update + old guard burn) in atomic DB transactions (`BEGIN ... COMMIT`). |
| **9** | **Race Conditions** | `MANDATORY` | Prevent concurrent quota bypass (`3 guards / 24h`, `5 load-test starts / 24h`) and duplicate active runs per operator via transactional DB checks + `RunManager` lock discipline. |
| **10** | **Row Locking** | `MANDATORY` | Use `SELECT ... FOR UPDATE` (or serialized conditional updates) when consuming guard quota or burning tokens across workers. |
| **11** | **Unique Constraints** | `MANDATORY` | Enforce `UNIQUE` constraints on `run_id`, `revoked_guard_ids.guard_id`, `user_profiles.user_key`, and email identities at the database level. |
| **12** | **Foreign Keys** | `MANDATORY` | Enforce foreign key integrity (`ON DELETE CASCADE` / `RESTRICT` as appropriate) across operator-scoped tables. |
| **13** | **Soft Deletes** | `MANDATORY` | Support safe soft-deletion timestamps (`deleted_at`) on user run archives & guard audit history before permanent GDPR purge windows; never delete burned guard tombstones prematurely. |
| **14** | **Pagination** | `MANDATORY` | Keep cursor-based pagination on `GET /api/history` (`limit <= 100`, default `25`, `< 25 KB` JSON per page without `timeseries_json` blobs). |

---

## Section 2 — Performance & Infrastructure (`#15`–`#36`)

| # | Problem / Check | Status | Pusher Web Application Clause |
| :---: | :--- | :--- | :--- |
| **15** | **Timezones** | `MANDATORY` | Store and compute all timestamps (`created_at`, `started_at`, `ended_at_iso`, `expires_at`) strictly in UTC ISO-8601 / UNIX epoch; format to local browser timezone only in UI components. |
| **16** | **Caching** | `MANDATORY` | Cache JWKS public keys (`jwks_cache_ttl_seconds = 3600`), static DNS lookups (`60s`), and `/api/system/limits` metadata cleanly in memory. |
| **17** | **Cache Invalidation** | `MANDATORY` | Invalidate operator cached target state immediately on `Kill ID`, `verify`, `POST /api/traffic/config`, and `PUT /api/profile`. |
| **18** | **Load Testing** | `MANDATORY` | Benchmark Pusher Web Application's own API & multi-process worker tiers under `2,000–5,000+ VU` synthetic targets before release. |
| **19** | **Cold Starts** | `MANDATORY` | Account for container/DB pool warmup delays via lightweight `/readyz` readiness probes before routing traffic; document cloud container sleep behavior. |
| **20** | **Timeouts** | `MANDATORY` | Enforce hard bounds (`request_timeout_sec` `2.0s–10.0s`, WS `0.05s` send timeout, target name probe `3.0s`, DNS lookup timeouts). |
| **21** | **Retries with Backoff** | `MANDATORY` | Use exponential backoff + jitter on transient Supabase JWKS/HTTP control-plane calls; never retry blind error storms during target load runs (which would skew RPS). |
| **22** | **Idempotency** | `MANDATORY` | Make `save_run()` (`ON CONFLICT(run_id) DO NOTHING`), `stop()`, guard revocation (`revoked_guard_ids`), and draft profile updates safely idempotent. |
| **23** | **Queues** | `MANDATORY` | Gate active runs cleanly via `RunManager` capacity queues & worker IPC delta queues without blocking FastAPI event loops. |
| **24** | **Background Jobs** | `MANDATORY` | Run orchestrators, PDF Vector exports (`run_in_executor` / thread pool), and heavy DB writes asynchronously off the request handler thread. |
| **25** | **Dead Letter Queues** | `MANDATORY` | Log and isolate failed persistence/webhook/job payloads with failure metadata so run telemetry summaries can be retried or inspected cleanly. |
| **26** | **Cron Jobs** | `MANDATORY` | Schedule periodic cleanup for expired active guard rows, stale WS disconnect checks, and temporary test artifacts with failure alerts. |
| **27** | **Webhooks** | `CONDITIONAL / N/A (YAGNI)` | Applicable only to Auth/Billing integrations if enabled; Pusher core communicates via authenticated REST + WebSockets. |
| **28** | **Webhook Retries** | `CONDITIONAL / N/A (YAGNI)` | Required only if Stripe/provider webhooks are activated (deduplicate by event ID). |
| **29** | **Debouncing** | `MANDATORY` | Debounce live URL reachability probes (`validate-url`), history search inputs, and rapid slider updates cleanly on the React client. |
| **30** | **Autoscaling** | `MANDATORY` | Scale stateless web/UI tiers horizontally while keeping sticky WS session awareness / coordinator state isolated per active run node. |
| **31** | **CDN** | `APP-ONLY` | Serve built static frontend assets (`frontend/dist/`) behind edge caching while explicitly **excluding** `/api/*` dynamic routes and flagging target CDNs via Pusher's CDN Cache Detector. |
| **32** | **Image Optimization** | `APP-ONLY` | Keep UI icons vector (`lucide-react` / inline SVG); compress any retained assets cleanly (`WebP`/optimized) and eliminate bloated raster downloads. |
| **33** | **Bundle Size** | `MANDATORY` | Maintain route code-splitting (`React.lazy` + `<Suspense>`) so every Vite JS chunk remains **under `500 kB`** with zero chunk warnings. |
| **34** | **Error Tracking** | `MANDATORY` | Capture unhandled backend exceptions and frontend crashes cleanly (e.g., Sentry-compatible hook) without leaking Bearer tokens, passwords, or target headers. |
| **35** | **Structured Logs** | `MANDATORY` | Emit structured JSON logs carrying `request_id`, `user_id` (or redacted key), `run_id`, and `status`—explicitly stripping secrets and request bodies. |
| **36** | **Uptime Monitoring** | `MANDATORY` | Configure external uptime pings against lightweight unauthenticated health endpoints (`GET /api/auth/health` / `/healthz`). |

---

## Section 3 — Reliability & System Management (`#37`–`#47`)

| # | Problem / Check | Status | Pusher Web Application Clause |
| :---: | :--- | :--- | :--- |
| **37** | **Alerts** | `MANDATORY` | Trigger operator/ops alerts on backend RAM > `85%`, container OOM risk, elevated HTTP 5xx rates, or DB pool exhaustion. |
| **38** | **Health Checks** | `MANDATORY` | Separate `/healthz` (process alive) from `/readyz` (PostgreSQL connectivity & worker health verified). |
| **39** | **Error Boundaries** | `MANDATORY` | Wrap React workspace views and telemetry charts inside `ErrorBoundary` components so one failed panel never blanks the entire app. |
| **40** | **Friendly Error Pages** | `MANDATORY` | Render clean plain-English 404/500 application states and diagnostic hints instead of raw Python/React stack traces. |
| **41** | **Status Page** | `APP-ONLY` | Provide a concise app operational status indicator/endpoint (`/api/system/limits` + health indicator) without marketing bloat. |
| **42** | **Rollbacks** | `MANDATORY` | Package immutable container/build artifacts so any faulty deployment rolls back to the prior known-good tag cleanly. |
| **43** | **Feature Flags** | `MANDATORY` | Support environment/config feature toggles (`sandbox`, multi-process threshold, strict mode) cleanly without unsafe code forks. |
| **44** | **Kill Switches** | `MANDATORY` | Built into core: Emergency Stop (`< 200 ms`), `Kill Active Guard ID`, `PUSHER_DISABLE_MULTIPROCESS`, and `15s` Client Disconnect Guard. |
| **45** | **Circuit Breakers** | `MANDATORY` | Core feature (`CircuitBreakers`): 5 consecutive 5xx / rolling >25% 5xx, 3x 429 in 3s / 403 WAF signature, p95 > ceiling / >30% timeouts, and host loop-lag starvation breaker. |
| **46** | **Fallbacks** | `MANDATORY` | HTTP status polling fallback (`runMonitor.js`) when WebSockets drop; `winloop` -> stdlib `asyncio` fallback; URL hostname fallback in Project Name detector. |
| **47** | **Postmortems** | `MANDATORY` | Record root cause, timeline, and preventive test/regression task in `supporting files/` after any outage or test failure incident. |

---

## Section 4 — Security (`#48`–`#58`)

| # | Problem / Check | Status | Pusher Web Application Clause |
| :---: | :--- | :--- | :--- |
| **48** | **Input Validation** | `MANDATORY` | Enforce strict Pydantic v2 models on every request (`target_url`, `ram_limit_mb >= 51`, `target_vus`, `journey_steps <= 10`, `< 4 KB` JSON payloads). |
| **49** | **SQL Injection** | `MANDATORY` | Use 100% parameterized queries across PostgreSQL/SQLite; prohibit string-interpolated user values in SQL statements. |
| **50** | **XSS** | `MANDATORY` | Escape all rendered strings via React JSX, validate error previews cleanly, enforce `X-Content-Type-Options: nosniff` & CSP headers, and disallow `dangerouslySetInnerHTML`. |
| **51** | **CSRF** | `MANDATORY` | Authenticate API mutations via explicit `Authorization: Bearer <jwt>` + `SameSite` cookie protections (`Strict` CORS origins, zero `*` wildcards). |
| **52** | **CORS** | `MANDATORY` | Restrict `allow_origins` to exact configured web app origins and explicitly permit required headers (`Authorization`, `Content-Type`, `X-Pusher-Device-ID`). |
| **53** | **SSRF** | `MANDATORY` | Enforce full IP blocklist (`127.x`, `10.x`, `172.16/12`, `192.168.x`, `169.254.169.254`), port whitelist (`80, 443, 8080, 8443`), and `PinnedSafeResolver` DNS pinning. |
| **54** | **Password Hashing** | `MANDATORY` | Delegate password hashing cleanly to Supabase Auth (`bcrypt`/`Argon2id`); never store raw or home-rolled password hashes inside Pusher tables. |
| **55** | **Session Expiry** | `MANDATORY` | Enforce JWT `exp` validation on REST + WebSocket loops (`resolve_operator` timeout), token refresh/re-auth, and global sign-out support. |
| **56** | **Token Rotation** | `MANDATORY` | Rotate Supabase JWTs, OAuth tokens, and Guard tokens on 48h expiry / `Kill ID`; immediately reject burned IDs in `revoked_guard_ids`. |
| **57** | **OAuth Scopes** | `MANDATORY` | Request minimal email/profile identity scopes on Google & GitHub OAuth sign-in. |
| **58** | **2FA** | `MANDATORY` | Support Supabase MFA / TOTP authenticator verification for operator accounts in production deployments. |

---

## Section 5 — Deployment & Development Workflow (`#59`–`#75`)

| # | Problem / Check | Status | Pusher Web Application Clause |
| :---: | :--- | :--- | :--- |
| **59** | **Webhook Signatures** | `CONDITIONAL / N/A (YAGNI)` | Verify HMAC cryptographic signatures strictly if/when incoming billing/auth webhooks are enabled. |
| **60** | **Upload Limits** | `MANDATORY` | Cap request JSON bodies (`<= 4 KB` journey step body), target probe reads (`<= 8 KB`), and target response streaming (`<= 10 MB` hard abort). |
| **61** | **Dependency Updates** | `MANDATORY` | Maintain locked versions (`uv.lock`, `package-lock.json`, `requirements.txt`) and run periodic `pip-audit` / `npm audit` CVE checks. |
| **62** | **Least Privilege** | `MANDATORY` | Never expose `SUPABASE_SECRET_KEY` to `frontend/`; scope service roles, API tokens, and container users to minimal non-root permissions. |
| **63** | **Git Branches** | `MANDATORY` | Protect `main`; build in `feature/*` branches (`github_workflow.md`). |
| **64** | **Code Review** | `MANDATORY` | Require PR review + verification checklist before merging into `main`. |
| **65** | **Tests** | `MANDATORY` | Run full backend `pytest`, frontend `node --test`, and Vite build gates in `supporting files/testing/` before shipping. |
| **66** | **CI/CD** | `MANDATORY` | Automate lint, unit/integration tests, and bundle-size (`< 500 kB`) checks on every Pull Request. |
| **67** | **Staging** | `MANDATORY` | Mirror production config (`PUSHER_MODE=production`, Postgres, reverse proxy, HTTPS/WSS) in staging prior to production rollout. |
| **68** | **Dev vs Prod** | `MANDATORY` | Isolate dev (`PUSHER_MODE=local_dev`), staging, and production DBs, OAuth callbacks, and secrets completely. |
| **69** | **Preview Deploys** | `MANDATORY` | Validate UI changes cleanly on isolated preview URLs / branches with strict staging origins. |
| **70** | **Seed Data** | `MANDATORY` | Provide clean local mock/sandbox fixtures inside `supporting files/testing/` (`mock_target_server.py`) without polluting production DBs. |
| **71** | **Versioning** | `MANDATORY` | Tag releases semantically (`vMAJOR.MINOR.PATCH`) and track API/migration versions explicitly. |
| **72** | **Changelogs** | `MANDATORY` | Record release changes clearly before each version tag. |
| **73** | **Infrastructure as Code** | `MANDATORY` | Define container runtime, health checks, start commands, and env schema via reproducible repo config (`Dockerfile` / PaaS spec / `.env.example`) rather than manual UI clicking. |
| **74** | **DNS** | `MANDATORY` | Configure clean A/AAAA/CNAME & lower TTL prior to domain cutover for zero-downtime app switches. |
| **75** | **SSL Renewal** | `MANDATORY` | Enforce automatic TLS/HTTPS + `WSS` certificate renewal on ingress/reverse proxy. |

---

## Section 6 — Email, Payments & Billing (`#76`–`#83`)

| # | Problem / Check | Status | Pusher Web Application Clause |
| :---: | :--- | :--- | :--- |
| **76** | **Email SPF + DKIM** | `MANDATORY` | Configure SPF, DKIM, and DMARC records on custom auth/SMTP domains so password resets and signup confirmations verify cleanly. |
| **77** | **Stripe Webhooks** | `CONDITIONAL / N/A (YAGNI)` | Not implemented for free core app. If paid SaaS billing is added later, enforce signature-verified webhooks as source of truth rather than redirect URLs. |
| **78** | **Failed Payments** | `CONDITIONAL / N/A (YAGNI)` | Defer unless Stripe billing is enabled; handle grace periods + dunning then. |
| **79** | **Refunds** | `CONDITIONAL / N/A (YAGNI)` | Defer unless paid subscriptions are enabled; revoke paid tier entitlements atomically on refund. |
| **80** | **Proration** | `CONDITIONAL / N/A (YAGNI)` | Defer unless paid mid-cycle upgrades are enabled. |
| **81** | **Sales Tax and VAT** | `CONDITIONAL / N/A (YAGNI)` | Defer unless commercial checkout is enabled (use Stripe Tax / Tax engine). |
| **82** | **Invoices** | `CONDITIONAL / N/A (YAGNI)` | Note: Pusher already exports Vector **Load Test PDF Reports** (`reportlab`); financial invoices apply only if billing is enabled. |
| **83** | **Usage Limits** | `MANDATORY` | Enforce strict per-user & host-wide quotas today: `3 guards / 24h`, `5 load-test starts / 24h`, single concurrent run per operator, `reserved_other_vus` + `reserved_other_ram_mb` ceiling, `max_safe_ram_mb`, and `duration_sec` caps. |

---

## Section 7 — User Data & Privacy (`#84`–`#90`)

| # | Problem / Check | Status | Pusher Web Application Clause |
| :---: | :--- | :--- | :--- |
| **84** | **Account Deletion** | `MANDATORY` | Provide authenticated operator account deletion removing PII profiles, saved journeys, and personal test runs across backend DB + Supabase Auth. |
| **85** | **Data Export** | `MANDATORY` | Operators can export profile metadata and run scorecards/PDFs (`GET /api/reports/{run_id}/export` & `/pdf`) cleanly scoped to their `user_id`. |
| **86** | **Privacy Policy** | `MANDATORY` | Serve accurate `/terms` and Privacy terms linked directly from the application Auth screen. |
| **87** | **Cookie Consent** | `APP-ONLY` | Store strictly necessary session tokens only; if optional third-party analytics is ever added, gate non-essential cookies behind explicit consent first. |
| **88** | **Analytics** | `APP-ONLY` | Keep operational telemetry metrics strictly free of target passwords, auth tokens, and operator PII. |
| **89** | **Accessibility** | `MANDATORY` | Maintain keyboard focus traversal, ARIA labels, semantic status roles (`role="status"` / `role="alert"`), and high-contrast `#FFFFFF` on `#011425` / `#242424` surfaces. |
| **90** | **SEO Basics** | `APP-ONLY (Anti-Website Rule)` | **Keep as Web Application, NOT Website**: Do **not** build public marketing sitemaps, blog funnels, or SEO landing pages. Set clean app `<title>`, `<meta name="robots" content="noindex">` on private console routes, and minimal `<meta description>`. |

---

## Section 8 — AI Application Development (`#91`–`#102`) — Explicit Scope Boundary

> [!IMPORTANT]
> **YAGNI Exclusion (`Don't add something not required`)**: Pusher Web Application is a deterministic HTTP load-testing & diagnostics engine. It does **NOT** include generative LLM chatbots, prompt pipelines, or RAG vector stores, and developers MUST NOT add AI dependencies or bloat unless explicitly commissioned later. Items `#91`–`#102` remain **N/A** by design and serve strictly as conditional gates if an AI module is ever approved:

| # | Problem / Check | Status | Pusher Boundary Clause |
| :---: | :--- | :--- | :--- |
| **91** | **Prompt Injection** | `N/A (Excluded Core)` | No LLM prompt input exists. If added later, isolate system instructions & sanitize user/target HTML inputs. |
| **92** | **Token Costs** | `N/A (Excluded Core)` | Zero AI API usage today; track token budgets per user only if AI is enabled later. |
| **93** | **Spend Caps** | `N/A (Excluded Core)` | Hard monthly spend cap required before enabling any external AI key. |
| **94** | **Context Limits** | `N/A (Excluded Core)` | Bound summaries deterministically (`512 B` error caps already active for metrics). |
| **95** | **Model Fallbacks** | `N/A (Excluded Core)` | Deterministic non-AI crash advisor rules run locally at zero cost. |
| **96** | **Streaming** | `N/A (Excluded Core)` | Live telemetry streams via 1s WebSockets (not LLM token streaming). |
| **97** | **Provider Rate Limits** | `N/A (Excluded Core)` | Only outbound HTTP target rate limits (`429` WAF breaker) apply today. |
| **98** | **Evals** | `N/A (Excluded Core)` | Verified via deterministic `pytest` + Node tests instead of probabilistic LLM evals. |
| **99** | **Hallucination Checks** | `N/A (Excluded Core)` | All capacity knees, `p95`, error breakdowns, and PDF values come strictly from measured histogram/count numbers (`Never fabricate metrics`). |
| **100** | **Embeddings** | `N/A (Excluded Core)` | Not used; history search uses exact parameterized SQL queries. |
| **101** | **Vector Search** | `N/A (Excluded Core)` | Not used; no vector DB dependency required. |
| **102** | **Caching AI Answers** | `N/A (Excluded Core)` | Not used; deterministic report calculations cache cleanly if needed. |

---

## Section 9 — Bonus Resilience Check (`#103`)

| # | Problem / Check | Status | Pusher Web Application Clause |
| :---: | :--- | :--- | :--- |
| **103** | **Disaster Recovery Drills** | `MANDATORY` | Document and rehearse full recovery drills (Supabase Postgres restore + secret rotation + DNS failover + fresh container spin-up) in staging before production sign-off. |
