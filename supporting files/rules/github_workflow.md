# GitHub Version Control, CI/CD & Manual Git Governance

> [!CAUTION]
> ## STRICT AI GOVERNANCE RULE
> **The AI assistant / system is 100% strictly forbidden from executing `git commit`, `git merge`, `git rebase`, or `git push` automatically.**
> **All Git commits, branch merges, and pushes to GitHub must be inspected and executed manually by the human developer. No exceptions.**

---

## 1. Branch Protection & Pull Request Flow
* **`main` is protected**: Direct force pushes and unreviewed direct commits to `main` are prohibited.
* Work inside dedicated feature branches (`feature/<scope>` or `fix/<scope>`), open a Pull Request, require CI verification + peer/owner review (`103` Clauses #63–#66), and merge cleanly after all checks pass.

---

## 2. Pre-Commit Developer Verification Checklist
Before staging or committing manually:
1. **Inspect Diff & Status**: Run `git status` and `git diff` — never run blind `git add .` / `git add -A` when secrets, logs, or temporary DBs exist.
2. **Zero Secret Leaks (`103` Clauses #1–#3)**: Verify `.env`, `.env.local`, Supabase service-role keys, OAuth client secrets, `pusher_guard*.py` downloads, and `*.db` / `*.sqlite` files are never tracked or in Git history. (Rotate immediately if ever exposed.)
3. **Run All Verification Suites**:
   - `py -m pytest "supporting files/testing/unit" -q`
   - `node --test` on frontend unit & fixture tests
   - `npm --prefix frontend run build` (`0` errors, all chunks `< 500 kB`)
4. **Strict Location Rule**: All test files stay in `supporting files/testing/`. Zero headless browsers (`playwright`, `puppeteer`, `selenium`) added to project dependencies.

---

## 3. Mandatory `.gitignore` Rules
Ensure `.gitignore` blocks:
* Secrets & env files: `.env`, `.env.local`, `.env.*.local`
* Local databases & artifacts: `*.db`, `*.sqlite`, `*.sqlite3`, `*.log`
* Dependencies & caches: `.venv/`, `node_modules/`, `__pycache__/`, `*.pyc`, `.pytest_cache/`, `frontend/dist/`
* OS junk: `Thumbs.db`, `.DS_Store`, `desktop.ini`
* Memory dumps: `*.hprof`, `*.heapsnapshot`

---

## 4. Automated CI/CD, Versioning & Rollbacks (`103` Clauses #42, #66, #69, #71, #72)
* Every PR triggers automated CI (backend `pytest`, frontend `node --test`, Vite production build, dependency audit) plus ephemeral preview verification before staging.
* Follow Semantic Versioning (`vMAJOR.MINOR.PATCH`) and maintain release notes (`CHANGELOG.md`) with verified one-click container/tag rollback capability (`#42`) in cloud deployments.
