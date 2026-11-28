# Team Collaboration, API Contracts & Production Engineering Standards

## 1. Modular Subsystem Boundaries
Pusher Web Application separates concerns strictly across three subsystems so changes remain testable and low-risk:

1. **`backend/api/` + `backend/core/` (API Control Plane, Multi-Tenant Persistence & Load Engine)**
   - REST routers (`auth_router.py`, `target_router.py`, `load_router.py`, `journey_router.py`, `report_router.py`, `profile_router.py`, `system_router.py`)
   - Engine & policy modules (`load_engine.py`, `worker_process.py`, `http_runner.py`, `run_manager.py`, `circuit_breakers.py`, `target_policy.py`, `target_service.py`, `report_service.py`, `pdf_report_service.py`, `crash_diagnosis.py`, `db_async.py`)
2. **`frontend/src/` (Authenticated Web Application SPA)**
   - App Shell (`App.jsx`, `LoginPage.jsx`, `AccountRecoveryPage.jsx`, `TermsPage.jsx`, `WafSetupPage.jsx`, `DashboardPage.jsx`)
   - Modular Dashboard Views (`OverviewBoxes.jsx`, `VerifyTargetView.jsx`, `TrafficSetupView.jsx`, `ApiBuilderView.jsx`, `TestHistoryView.jsx`, `ReportsView.jsx`, `ProfileView.jsx`) + Shared Visuals (`ProjectHealthChart.jsx`, `FailureDiagnosisCard.jsx`)
   - Client Helpers (`operatorApi.js`, `runMonitor.js`, `telemetry.js`, `targetInput.js`, `trafficProfile.js`, `journeyLaunch.js`, `supabaseClient.js`)
3. **`supporting files/` (Governance, Blueprints & Verification)**
   - `rules/`, `plans/`, `testing/` (exclusive location for tests, mocks, benchmarks, and audits—zero test scripts inside `backend/` or `frontend/src/`).

---

## 2. API-Contract-First & Database Migration Rules

1. **Schema Consistency**: Every REST & WebSocket payload (`GET /api/load/status`, `/api/load/ws`, `POST /api/load/start`, `GET /api/history`, `GET /api/reports/{run_id}`) MUST preserve consistent field types and names across FastAPI Pydantic models, PostgreSQL/SQLite persistence, and `frontend/src/lib/telemetry.js`.
2. **Versioned Database Migrations + Rollback Discipline (`103` Clauses #4–#5)**:
   - Never run ad-hoc manual table edits directly on production databases.
   - Maintain idempotent versioned SQL migration scripts (`migrations/versions/`) with explicit rollback statements before applying changes to staging/production Supabase PostgreSQL.
3. **Environment Separation (`dev` vs `staging` vs `production`)**:
   - Separate Supabase projects/databases, JWT keys, `PUSHER_DB_PATH` / `DATABASE_URL`, and storage buckets strictly across local dev, staging, and production.
   - Startup refuses insecure defaults if `PUSHER_MODE=production` with missing Supabase JWKS/JWT config or `PUSHER_OFFLINE_DEV=true`.
4. **Dependency Lockfiles**:
   - Pin all Python dependencies (`pyproject.toml`, `uv.lock`, `backend/requirements.txt`) and Node dependencies (`frontend/package.json`, `frontend/package-lock.json`) immediately upon installation.
   - Review/update dependencies regularly for CVEs without unverified major upgrades.
5. **Same-Origin Proxy Contract**:
   - Frontend calls `/api/*` relative paths; Vite dev proxy (`vite.config.js`) and production ingress forward HTTP + WebSocket upgrades (`Connection: upgrade`, `Upgrade: websocket`) cleanly with `X-Pusher-Device-ID` and `Authorization` headers preserved.
