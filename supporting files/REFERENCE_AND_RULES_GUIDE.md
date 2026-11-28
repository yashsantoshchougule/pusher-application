# Pusher Web Application — Rules & Reference Integration Guide

> **Always activate and follow [`enforcing-pusher-webapp-rules`](../.agents/skills/enforcing-pusher-webapp-rules/SKILL.md) before designing, coding, or reviewing any change.**

---

## 1. Mandatory Rules Compliance
Every contributor and AI agent working inside `C:\yash\projects\pusher web application` MUST read and comply strictly with:
1. [Operational Directive & Locked 5-Color Design System](./rules/operational_directive_research_and_verification.md)
2. [System Architecture & Web App Standards](./rules/architecture_and_standards.md)
3. [Production Readiness 103 Clauses](./rules/production_readiness_103_clauses.md)
4. Subsystem rules: [Memory Management](./rules/memory_management.md), [Safety Limits](./rules/safety_limits.md), [Target Verification](./rules/target_verification.md), [Team Collaboration](./rules/team_collaboration.md), and [GitHub Workflow](./rules/github_workflow.md)
5. Target feature specifications in [pusher features and details](./pusher%20features%20and%20details/README.md), plans in [plans](./plans/README.md), and testing guidelines in [testing/README.md](./testing/README.md).

---

## 2. How to Reference the Baseline Pusher Project (`C:\yash\projects\pusher`)
When building or upgrading any feature in **Pusher Web Application**, inspect the baseline implementation inside `C:\yash\projects\pusher` (`backend/core/`, `backend/api/`, `frontend/src/`, `supporting files/`) **AND run every item through the Applicability Filter below before porting**:

| Feature / Mechanism in `C:\yash\projects\pusher` | Applicable to Web App? | Required Adaptation Before Porting |
| :--- | :--- | :--- |
| **Auth, OAuth, `/terms`, `/auth/recovery`, Profile (`>= 51 MB`)** | **Yes** | Keep app-only routes; drop any `'website'` marketing view references. |
| **48h `pusher_guard.py`, SSRF Blocklist, `PinnedSafeResolver`, 8 KB Project Name Auto-Detect** | **Yes** | Persist active/revoked guard tables in Supabase PostgreSQL instead of local SQLite. |
| **Multi-Process `WorkerRunner`, `AiohttpLoadClient`, `4 KB` Chunk Discard, `RunManager`** | **Yes (with upgrades)** | Add Linux cgroup RAM detection (`min(psutil, cgroup) * 0.75`) and host-wide `reserved_other_ram_mb` quotas across concurrent operators. |
| **3 Circuit Breakers, Host Loop-Lag Guard, 15s WS Disconnect Guard, `< 200ms` Stop, CDN Detector** | **Yes** | Preserve identically; keep headless API tests unaffected by disconnect watchdog. |
| **1s WS + HTTP Fallback, `ProjectHealthChart`, Crash Diagnosis, Vector PDF Export** | **Yes** | Re-theme strictly to `#011425`, `#242424`, `#1F4959`, `#5C7C89`, `#FFFFFF`; keep Vite chunks `< 500 kB`. |
| **SQLite `pusher_runs.db` as Primary Store** | **Local Unit Tests Only** | Cloud production MUST use pooled Supabase PostgreSQL + versioned up/down migrations (`103` Clauses `#1`–`#15`). |
| **`website` / Brochure Views, Marketing SEO, Uncommissioned AI/Billing** | **NO (Exclude)** | Explicitly forbidden per App-Only Rule (`Clause #90`) & `YAGNI` (`Clauses #77–#82`, `#91–#102`). |

---

## 3. Verification Before Finishing Any Task
Run `py "supporting files/testing/unit/verify_docs_integrity.py"`, all unit/integration tests inside `supporting files/testing/`, and production UI build checks cleanly before reporting completion.

