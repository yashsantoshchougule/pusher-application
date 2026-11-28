# Feature 05 — Telemetry, Crash Diagnosis, Reports & Vector PDF Export

## Overview
Delivers low-overhead real-time observability, automated endpoint failure root-causing, lightweight paginated history, Before-vs-After comparison, and client/manager-ready Vector PDF reports.

## Core Capabilities
1. **1-Second Live WebSocket + HTTP Fallback Stream (`load_router.py`, `runMonitor.js`, `telemetry.js`)**:
   - WebSocket `/api/load/ws` sends `SNAPSHOT` on connect (verifying JWT & expiry) and pushes 1s `TICK`, `START`, `STOP`, `COMPLETE`, and `CIRCUIT_TRIPPED` events.
   - `runMonitor.js` handles resilient HTTP `/api/load/status` fallback, monotonic `status_revision` guards against out-of-order frames, and terminal verdict reconciliation.
   - Uses O(1) quantized `RollingMetricsWindow` tenths-of-ms slices & fixed latency buckets (`p50`, `p90`, `p95`, `p99`, `max_ms`) under `< 5 MB` RAM.
2. **Unified Project Health Graph (`ProjectHealthChart.jsx`)**:
   - Shared single clean SVG/Chart component displaying Traffic Users (`VUs`), Requests/Sec (`RPS`), Response Time (`p95 ms`), and Error `%`, with a red crash/issue inflection marker.
   - Identical visual model rendered live in `1. Dashboard`, inline inside `5. Test History` rows, full-width inside `6. Reports`, and inside exported PDFs.
3. **Crash & Failure Point Diagnosis (`crash_diagnosis.py`, `FailureDiagnosisCard.jsx`)**:
   - Aggregates lightweight counters per endpoint/step (`part_name`, `method`, `path`, `total_requests`, `failed_requests`, `error_rate_pct`, `p95_ms`, `first_error_at_sec`, `first_error_at_vus`, `top_errors` across HTTP `4xx`/`429`/`5xx`, `TIMEOUT`, `NETWORK_ERROR`, `EXTRACTION_FAILED`).
   - Synthesizes plain-English `crash_summary` (`verdict`, `headline`, `first_failure_sec`, `first_failure_vus`, `failing_part`, `reason_detail`).
4. **Knee-of-Curve Capacity Analysis, History Pagination & Comparison (`report_service.py`)**:
   - Detects optimal concurrency, linear range, and cliff saturation point (`detect_knee_of_curve`).
   - Cursor-paginated `GET /api/history` (`limit <= 100`, default `25`, strictly `< 25 KB` JSON per page) with search, mode, verdict filters, 1-click **Clone Config**, and 2-run Before-vs-After delta comparison (`POST /api/reports/compare`).
5. **Vector PDF & JSON Report Exports (`report_router.py`, `pdf_report_service.py`)**:
   - `GET /api/reports/{run_id}/pdf` generates crisp **Vector `reportlab` PDFs** containing Project Name header, Target URL, KPI tiles, Vector Health Chart with crash point marker, Failure Breakdown table, and Verdict summary (`Content-Disposition` filename `pusher-<slug>-<run_id>.pdf`).
   - `GET /api/reports/{run_id}/export` exports complete structured JSON scorecards.
