---
name: enforcing-pusher-webapp-rules
description: Use when planning, designing, coding, reviewing, debugging, or testing any task in Pusher Web Application, before touching files or proposing shortcuts.
---

# Enforcing Pusher Web Application Rules & Specs

**Violating the letter of any rule file is violating the spirit of the rules.** No feature, hotfix, or shortcut may bypass `supporting files/` or `supporting files/pusher features and details/` inside `C:\yash\projects\pusher web application`.

## Mandatory Pre-Work Gate (Run Before Every Task)

1. Inside `C:\yash\projects\pusher web application`, read:
   - `supporting files/REFERENCE_AND_RULES_GUIDE.md` (rules + Pusher reference applicability filter)
   - `supporting files/rules/operational_directive_research_and_verification.md`
   - `supporting files/rules/architecture_and_standards.md`
   - `supporting files/rules/production_readiness_103_clauses.md`
2. Read the matching subsystem rules (`memory_management.md`, `safety_limits.md`, `target_verification.md`, `team_collaboration.md`, `github_workflow.md`) and `supporting files/pusher features and details/` spec.
3. When referencing `C:\yash\projects\pusher` for existing features, **evaluate Web-App applicability first**: never copy `'website'` landing routes, ephemeral SQLite production persistence, or stale light/olive themes blindly.

## Hard Non-Negotiable Clauses

* **App-Only (`No Website`):** Reject brochure homepages, `/website`, `/pricing` funnels, and marketing SEO (`Clause #90`). Allow Auth/Console + `/auth/forgot`, `/auth/recovery`, `/terms` only.
* **Cloud Multi-Tenant Persistence:** Production uses pooled Supabase PostgreSQL + versioned up/down migrations (`Clauses #1–#15`), UTC timestamps, and `user_id` isolation (`pusher_runs.db` is local/unit-test only).
* **Memory & Transport:** Async `aiohttp` (`llhttp` + `uvloop`/`winloop`), `4 KB` chunk discard (`10 MB` cap, `512 B` error preview), `51 MB` RAM floor, `min(psutil, linux_cgroup) * 0.75` (`<= 4,096 MB`), and `RunManager` VU + RAM quotas. Headless browsers (Playwright/Puppeteer/Selenium) are **banned**.
* **Security & Safety:** SSRF blocklist + `PinnedSafeResolver`, 48h `pusher_guard.py` (`3/day`, SHA-256, `X-Pusher-Device-ID`), 3 breakers, 15s WS disconnect abort, `< 200ms` stop, CDN hit warning (`> 50%`).
* **Locked 5-Color Dark UI:** `#011425`, `#242424`, `#1F4959`, `#5C7C89`, `#FFFFFF`. Keep Vite chunks `< 500 kB`.
* **Strict YAGNI Exclusion:** Reject uncommissioned AI/LLM (`#91–#102`), unrequested Stripe billing (`#77–#82`), and unfinished placeholders.
* **Testing & Git:** Keep tests inside `supporting files/testing/`. Never execute `git commit`, `git merge`, or `git push`.

## Rationalizations & Red Flags — STOP Immediately

| Excuse | Rule Reality |
| :--- | :--- |
| "Keep SQLite for MVP to ship fast" | Fails ephemeral cloud deploys & violates `#1–#15` Postgres rules. Reject it. |
| "Add `/` landing + `/pricing` + SEO sitemap" | Explicitly forbidden. Keep Pusher as an authenticated Web Application only. |
| "Port feature as-is from `pusher` website repo" | Must pass Web-App Applicability Filter (`REFERENCE_AND_RULES_GUIDE.md`) first. |
| "Add AI chatbot / Stripe stub for completeness" | Forbidden scope bloat (`#77–#82`, `#91–#102`). Reject unless requested. |

## Verification Gate

Run `py "supporting files/testing/unit/verify_docs_integrity.py"`, all `pytest` / `node --test` suites, and `npm --prefix frontend run build` (`0` errors, `< 500 kB` chunks) before reporting completion.
