# Operational Directive: Methodical Research & Verification Engine (Pusher Web Application)

## Rule 0: Priority of Execution Discipline
Every architectural change, feature build, schema migration, or bug fix inside **Pusher Web Application** MUST follow this strict 4-phase workflow without rushing or skipping verification.

---

## 1. The Mandatory 4-Phase Execution Workflow

1. **Phase 1 — Understand Intent & Motive (`Why`)**
   - Identify whether a request belongs strictly to the **Pusher Web Application** (authenticated load-testing console, API/WebSocket engine, multi-tenant data layer).
   - **App-Only Boundary Clause**: Pusher is a **web application**, NOT a public marketing brochure or website. Do **not** add landing-page marketing copy, brochure carousels, blog routes, or unneeded features (such as AI/LLM modules or billing systems) unless explicitly requested.
2. **Phase 2 — Deep Research & Planning (`How`)**
   - Inspect existing backend routers, core invariants, database schema/migrations, frontend state flows, and applicable rules in `supporting files/rules/` before modifying files.
   - Cross-check applicable items in [`production_readiness_103_clauses.md`](./production_readiness_103_clauses.md) so no concurrency race, memory leak, SSRF vector, or multi-tenant data leak is introduced.
   - Record design blueprints inside `supporting files/plans/` before implementing structural changes.
3. **Phase 3 — Controlled Implementation (`Action`)**
   - Keep code modular, single-purpose, and cleanly separated between Frontend Web App (`frontend/`), Backend Control Plane & Load Engine (`backend/`), and Verification (`supporting files/testing/`).
   - Enforce all resource guardrails (4 KB streaming discard, container-aware host RAM cap, 70% FD ceiling, O(1) histogram telemetry).
   - Never leave unfinished placeholders, stub handlers, or unverified claims behind.
4. **Phase 4 — Verification & Cross-Check (`Verify`)**
   - Prove correctness via automated Python (`pytest`) suites, Node/frontend build & unit tests (`< 500 kB` chunk cap), and live loopback/staging checks before marking work complete.

---

## 2. Locked 5-Color Design System (`methodical_research_engine_plan.md`)

All Pusher Web Application interfaces (Auth Screen, Workspace Shell, Cards, Modals, Telemetry Charts) MUST standardize on the locked 5-color palette:

| Token Role | Hex | Usage Rules |
| :--- | :--- | :--- |
| **Canvas Background** | `#011425` | Deep Midnight application canvas, terminal/telemetry backdrops, recessed chart tracks |
| **Card & Panel Surfaces** | `#242424` | Dark Charcoal Bento cards, sidebar frames, modals, and form containers |
| **Primary Accent / CTA** | `#1F4959` | Ocean Teal primary buttons (`START LOAD TEST`), active navigation items, primary chart telemetry curves |
| **Borders & Muted Labels** | `#5C7C89` | Slate Blue-Gray `1px`/`2px` card borders, grid axes, secondary metadata, disabled badges |
| **Primary Typography** | `#FFFFFF` | Crisp White headings, primary KPI numbers (`RPS`, `P95`, `Active VUs`), high-contrast CTA labels |

* Semantic state accents (amber warnings for CDN cache / lag advisories, rose/red for `CIRCUIT_BREAKER` & Emergency Stop `< 200ms` abort, emerald for `PASSED` / `ARMED`) may only be applied to status badges and alert banners—never overriding the core 5-color layout structure.

---

## 3. Core Non-Negotiable Clauses

1. **Web Application Only**: Zero public website/brochure routes; unauthenticated visitors land directly on the Login / Sign-Up application gate (plus legal `/terms` & `/auth/recovery` functional routes).
2. **Multi-Tenant Isolation**: Every table, active target state, guard registry, history list, and WebSocket stream is strictly scoped by verified operator `user_id` (`auth_deps` + PostgreSQL RLS).
3. **Resource & Security Safety**: Every outbound request obeys [`memory_management.md`](./memory_management.md), [`safety_limits.md`](./safety_limits.md), and [`target_verification.md`](./target_verification.md).
4. **Zero Scope Bloat (`YAGNI`)**: Do not install headless browser engines, unneeded AI SDKs, or unconfigured third-party billing frameworks.
5. **Human-Only Git Control**: Follows [`github_workflow.md`](./github_workflow.md) — no AI commits, merges, or pushes.
