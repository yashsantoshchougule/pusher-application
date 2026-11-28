# Testing Directory Guidelines & Multi-Tenant Cloud Verification Manual

## 1. Exclusive Purpose of `supporting files/testing/`
This directory is the **mandatory, exclusive location** for all testing artifacts in Pusher Web Application:
* `unit/`: Automated backend (`pytest`), frontend (`node --test`), and documentation integrity tests.
* `mocks/`: Local standalone HTTP/WebSocket mock targets (`mock_target_server.py`) simulating `200`, `429`, `5xx`, slow latency, and CDN hit headers.
* `benchmarks/`: Memory, concurrency, multi-process IPC, and event-loop lag benchmarks verifying `< 500 MB` default behavior and high-VU bounds.
* `verification/`: Release checklists, visual palette hex samplers, smoke test scripts, and staging verification utilities.

> **STRICT RULE**: Never place test scripts, mock servers, or temporary SQLite/benchmark outputs inside application source folders (`backend/` or `frontend/src/`) or the repository root.

---

## 2. Multi-Tenant & Cloud Test Isolation Rules (`103` Clauses #65–#70)

1. **Zero Production Leakage**: Automated tests MUST use temporary isolated SQLite files (`tmp_path` via `PUSHER_DB_PATH` override) or a dedicated staging/test Postgres schema—never production Supabase credentials.
2. **Environment Guardrails**: Keep `PUSHER_MODE=local_dev` + `PUSHER_OFFLINE_DEV=true` scoped solely to local loopback unit/smoke verification.
3. **Mandatory Verification Gates Before Release**:
   - **Rule & Spec Integrity**: `py "supporting files/testing/unit/verify_docs_integrity.py"`
   - **Safety Circuit Breakers & Disconnect Guard**: `pytest` covering 5xx consecutive/rolling, 429/403 WAF, latency p95, and 15s WS disconnect abort.
   - **Container RAM, FD & Multi-Tenant Quotas**: Verify cgroup memory capping (`min(psutil, cgroup) * 0.75`), `>= 51 MB` RAM parity, `RunManager` VU + RAM reservations, and `< 25 KB` paginated history responses.
   - **Frontend Build & View Contracts**: Verify Vite build outputs `0` errors and **zero** chunks `>= 500 kB`.
