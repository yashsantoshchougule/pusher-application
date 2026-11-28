# Master Plan: Pusher Multi-Tenant Cloud Web Application Foundation

## 1. Objective
Build **Pusher Web Application** strictly as an authenticated, multi-tenant **cloud load-testing web application** (zero brochure/marketing website routes), incorporating all verified features from Pusher while upgrading persistence, container resource governance, and visual consistency to production cloud standards.

---

## 2. Core Architectural Upgrades Required Beyond Single-Node Prototype

### Upgrade 1 — Database Layer: Local SQLite (`pusher_runs.db`) → Supabase PostgreSQL
* **Why**: Cloud containers have ephemeral filesystems; deploys or scaling wipe local SQLite files and prevent multi-instance consistency.
* **Action**:
  - Migrate schema (`test_runs`, `active_target_state`, `user_profiles`, `journey_configs`, `revoked_guard_ids`, `guard_generation_log`) into versioned PostgreSQL migrations + reversible `down` rollbacks (`103` #4–#5).
  - Add composite indexes `(user_id, created_at DESC, run_id DESC)`, unique constraints, foreign keys, soft deletes (`deleted_at`), UTC timestamps, and atomic transactions + `SELECT ... FOR UPDATE` row locks (`103` #1–#15).
  - Use bounded async Postgres connection pooling (`asyncpg` / Supabase pooler) and keep local SQLite strictly for isolated unit testing (`tmp_path`).

### Upgrade 2 — Container-Aware RAM & Multi-Tenant Host Quotas
* **Why**: Inside Docker/Kubernetes/PaaS containers, `psutil.virtual_memory().total` can return bare-metal node RAM instead of the container's real cgroup memory cap, and concurrent operators can oversubscribe total host RAM.
* **Action**:
  - Combine `psutil` host memory with Linux `/sys/fs/cgroup/memory.max` (v2) / `memory.limit_in_bytes` (v1) via `min(psutil_mb, cgroup_mb)`.
  - Extend `RunManager` to track **both** concurrent `reserved_other_vus` and concurrent `reserved_other_ram_mb` against `max_safe_ram_mb`, plus enforce configurable per-tenant quotas (`103` #83).
  - Align `51 MB` RAM floor uniformly across Profile and Load engines.

### Upgrade 3 — App-Only Shell & Locked 5-Color Dark UI (`methodical_research_engine_plan.md`)
* **Why**: Eliminate website/brochure clutter and apply the unified high-contrast dark theme across Auth + 7 Dashboard views.
* **Action**:
  - Remove public `'website'` marketing view routes from `App.jsx`; route `/` directly to authenticated Console or Login Gate (`/auth/forgot`, `/auth/recovery`, `/terms` retained).
  - Enforce `#011425` canvas, `#242424` surfaces, `#1F4959` primary CTAs/charts, `#5C7C89` borders/muted copy, and `#FFFFFF` typography.
  - Maintain lazy route splitting (`< 500 kB` Vite chunks) and wrap workspace views in React `ErrorBoundary` (`103` #33, #39).

### Upgrade 4 — Production Reliability, Security & Ops Readiness (`103` Clauses)
* Separate `/healthz` and `/readyz` checks; structured JSON logs with secret redaction; `< 200ms` Emergency Stop & `15s` Client Disconnect Guard; SSRF + `PinnedSafeResolver`; strict same-origin CORS (`X-Pusher-Device-ID`); automated CI tests + staging Supabase restore drills (`103` #103).
* Keep AI modules (`#91–#102`), marketing SEO (`#90`), and uncommissioned Stripe checkout (`#77–#82`) out of scope per `YAGNI`.
