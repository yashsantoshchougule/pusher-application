# SEC-2B-03 — `crash_diagnosis.py` & `report_service.py` Gaps

**Priority:** Must Fix (#3 in [Master Report](./00-master-report.md))  
**Governing Rules & Specs:** [`05_telemetry_crash_diagnosis_reports_and_pdf.md`](../../pusher%20features%20and%20details/05_telemetry_crash_diagnosis_reports_and_pdf.md), [`operational_directive_research_and_verification.md`](../../rules/operational_directive_research_and_verification.md), [`00-master-report.md`](./00-master-report.md)

---

## 1. Problem, Visible Impact & Root Cause

1. **Negative Index Wraparound on Integer-Bucket Overflow Percentile (`backend/core/crash_diagnosis.py:113`):**
   - `histogram_percentile(buckets, percentile, overflow_latencies)` has two branches: precise integer millisecond buckets (`#L104-114`) and legacy coarse string buckets (`#L115-148`).
   - While the legacy coarse branch clamps `max(0, min(len(sorted_over) - 1, ...))` (`#L134-141`), the integer-bucket overflow branch computes `samples[min(len(samples) - 1, int((rank - 1) * len(samples) / overflow))]` **without** `max(0, ...)`.
   - When `rank < 1.0` remaining after summing integer buckets (for example `1` request in `"b_over"` and `9` in `10ms` at `95th` percentile gives `rank = 0.5`), if `(rank - 1) * len(samples) / overflow <= -1.0` (e.g., multiple captured overflow samples across fewer remaining slots), the computed negative index reads from the tail (`samples[-1]`, `samples[-2]`, ...) rather than the smallest overflow sample `samples[0]`.
2. **Dropped Diagnosis Fields in Projected Reports (`backend/core/report_service.py:191-197`):**
   - `compute_crash_diagnosis()` populates and persists `headline`, `primary_cause`, `severity`, `dominant_failure_mode`, `evidence`, `recommendations`, `first_failure_second`, `first_failure_vus`, and `failed_parts`.
   - When `prepare_report()` projects `crash_summary` for `/api/reports/{run_id}` and `/api/reports/{run_id}/export`, it only returns `headline`, `first_failure_second`, `first_failure_vus`, `first_failure_part`, and `primary_cause`, silently dropping `severity`, `dominant_failure_mode`, `evidence`, and `recommendations`.
   - **Check Consumers (`ReportDetail.jsx`):** Ensure `FailureDiagnosis` (`frontend/src/pages/workspace/ReportDetail.jsx`) continues working cleanly while rendering sanitized `severity` / `evidence` / `recommendations` if present without breaking historical runs or Playwright-free Vite bundle limits.

---

## 2. Expected Behavior & Acceptance Criteria

1. **`backend/core/crash_diagnosis.py` (`histogram_percentile` `#L110-114`):**
   - Filter/sort `samples = sorted(float(x) for x in overflow_latencies)` safely and clamp index with `max(0, min(len(samples) - 1, int((rank - 1) * len(samples) / overflow)))`.
2. **`backend/core/report_service.py` (`prepare_report` `#L191-197`):**
   - Preserve sanitized `severity`, `dominant_failure_mode`, `evidence` (bounded list of redacted strings), and `recommendations` (bounded list of redacted strings) inside `report["crash_summary"]` while keeping full backward compatibility (`None` / `[]`) when absent in legacy rows.
   - Surface sanitized `evidence` / `recommendations` safely in `FailureDiagnosis` inside `ReportDetail.jsx` if present (using dark-palette badge/list styling, zero secrets, Vite chunks `< 500 kB`).
3. **Tests:**
   - Assert `histogram_percentile` with `rank < 1` remaining into `b_over` returns `samples[0]` (NOT `samples[-1]`) in `test_part4_load_engine_and_breakers.py`.
   - Assert `/api/reports/{id}/export` and `/api/reports/{id}` retain redacted `severity`, `dominant_failure_mode`, `evidence`, and `recommendations` without leaking secrets in `test_part5_reports.py`.

---

## 3. Detailed Implementation Prompt & Ordered Steps

1. Fix integer-bucket overflow index clamping in [`backend/core/crash_diagnosis.py`](../../../backend/core/crash_diagnosis.py#L110-L114).
2. Update `prepare_report()` in [`backend/core/report_service.py`](../../../backend/core/report_service.py#L191-L197) to project redacted `severity`, `dominant_failure_mode`, `evidence`, and `recommendations` cleanly.
3. Update `FailureDiagnosis` in [`frontend/src/pages/workspace/ReportDetail.jsx`](../../../frontend/src/pages/workspace/ReportDetail.jsx) to display `severity` / `evidence` / `recommendations` cleanly when present.
4. Add unit tests in [`test_part4_load_engine_and_breakers.py`](../../testing/unit/test_part4_load_engine_and_breakers.py) and [`test_part5_reports.py`](../../testing/unit/test_part5_reports.py), run `pytest`, `vite build`, and `verify_docs_integrity.py`, then record verification results in `SEC-2B-03-result.md` and [`00-master-report.md`](./00-master-report.md).
