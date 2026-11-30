# SEC-2B-04 - Vector PDF vs Live Chart Divergence

## Issue
- **ID:** `SEC-2B-04` (`Must Fix`, #4 in [Master Report](./00-master-report.md))
- **Symptom:** `pdf_report_service.py` used series colors (`#D2EAFF`, `#F87171`, `#FFFFFF`, `#74B2C9`) that diverged from `ProjectHealthChart.jsx` (`#5C7C89` with fill, `#9DE5BF`, `#FCA5A5`, `#C4CFD4`), omitted the `effective_p95_ceiling_ms` dashed threshold line and `Smooth` / `Slowing` / `Overloaded` zone shading, and rendered `headline`, `capacity_reason`, and `first failure` through single-line truncating `_label(...)` calls at fixed Y coordinates.
- **Impact:** Exported vector PDF reports mismatched live dashboard charts visually and truncated multi-sentence crash headlines and capacity reasoning with `...`.

## How it occurred
- `pdf_report_service.py` only passed `points` and `failure` into `_plot(...)`, hardcoded hardcoded Y positions (`404`, `384`, `369`, `346`, `324`) without `simpleSplit`, and retained older hex colors instead of matching `frontend/src/index.css`.

## How it was solved
- **Plan:** [`SEC-2B-04-vector-pdf-chart-parity.md`](./SEC-2B-04-vector-pdf-chart-parity.md)
- **Live-Chart Visual Parity (`backend/core/pdf_report_service.py`):**
  - Updated series palette (`VUs #5C7C89` + `0.20` area fill, `P95 #9DE5BF`, `Errors/Trip #FCA5A5`, `Throughput #C4CFD4` dashed, `CANVAS #011425` plot backdrop), matching `ProjectHealthChart.jsx` latency/error scales.
  - Added `latency_ceiling` parameter (`report.get("effective_p95_ceiling_ms")`) to `_plot(...)` rendering `Smooth`, `Slowing`, and `Overloaded` translucent bands plus the dashed P95 ceiling threshold line (`ACCENT #1F4959`) and legend/footer metadata while keeping `100%` vector output (`b"/Subtype /Image" not in pdf`).
- **Multi-Line Wrapped Summary Layout:** Replaced truncated summary `_label(...)` calls with `_draw_wrapped(...)` (`simpleSplit`) advancing a dynamic `y` cursor cleanly into `"Endpoint failure breakdown"` with automatic pagination overflow handling.

## Testing
- `.venv\Scripts\python.exe -m pytest "supporting files/testing/unit/test_part5_reports.py" -v` → **exit `0`**: `8 passed, 1 warning in 3.95s` (including `test_vector_pdf_matches_chart_zones_palette_and_wraps_long_summary`).

## Result
- **Status:** `Resolved` across PDF export endpoints and vector PDF structure tests.
