# SEC-2B-03 - `crash_diagnosis.py` & `report_service.py` Gaps

## Issue
- **ID:** `SEC-2B-03` (`Must Fix`, #3 in [Master Report](./00-master-report.md))
- **Symptom:**
  - `histogram_percentile` in `backend/core/crash_diagnosis.py:113` omitted `max(0, ...)` on its integer-bucket overflow percentile index, so a remainder `rank < 1.0` could produce a negative index and read `samples[-1]` (the largest outlier) instead of clamping at `samples[0]`.
  - `prepare_report` in `backend/core/report_service.py:191-197` projected only 5 keys of `crash_summary`, discarding `severity`, `dominant_failure_mode`, `evidence`, and `recommendations`.
- **Impact:** Percentile overflow math could return maximum tail latency for sub-1 overflow rank remainders, and report JSON/PDF/UI consumers lost severity tags, failure mode classification, observed evidence bullets, and actionable recommendations.

## How it occurred
- The coarse-bucket branch (`crash_diagnosis.py:134`) included `max(0, ...)`, while the precise integer-bucket branch (`#L113`) omitted the lower bound.
- `report_service.prepare_report()` manually picked a subset of `crash_summary_json` keys before adding `severity`, `dominant_failure_mode`, `evidence`, and `recommendations`.

## How it was solved
- **Plan:** [`SEC-2B-03-crash-diagnosis-and-report-projection.md`](./SEC-2B-03-crash-diagnosis-and-report-projection.md)
- **Percentile Lower-Bound Fix (`backend/core/crash_diagnosis.py`):** Sorted overflow samples as `float` and clamped the overflow index with `max(0, min(len(samples) - 1, int((rank - 1) * len(samples) / overflow)))`.
- **Full `crash_summary` Projection (`backend/core/report_service.py`):** Added `_text_list` and included redacted `severity`, `dominant_failure_mode`, `evidence`, and `recommendations` inside `prepare_report()["crash_summary"]`.
- **Report Diagnosis UI (`frontend/src/pages/workspace/ReportDetail.jsx`):** Displayed `dominant_failure_mode`, `severity` badge, `evidence`, and `recommendations` cleanly inside `FailureDiagnosis` when present.

## Testing
- `.venv\Scripts\python.exe -m pytest "supporting files/testing/unit/test_part5_reports.py" -v` → **exit `0`**: `7 passed, 1 warning in 3.56s`.
- `.venv\Scripts\python.exe -m pytest "supporting files/testing/unit/test_part4_load_engine_and_breakers.py" -k "crash_diagnosis"` → passed `test_crash_diagnosis_and_histogram_percentile` including negative overflow rank clamping (`10500.0`).
- `npm --prefix frontend run build` → **exit `0`**: `1542 modules transformed`, built cleanly in `9.20s` (all chunks `< 500 kB`).

## Result
- **Status:** `Resolved` across unit tests, report API exports, and UI bundle build.
