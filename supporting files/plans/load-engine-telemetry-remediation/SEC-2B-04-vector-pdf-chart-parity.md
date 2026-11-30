# SEC-2B-04 — Vector PDF vs Live Chart Divergence

**Priority:** Must Fix (#4 in [Master Report](./00-master-report.md))  
**Governing Rules & Specs:** [`operational_directive_research_and_verification.md`](../../rules/operational_directive_research_and_verification.md), [`05_telemetry_crash_diagnosis_reports_and_pdf.md`](../../pusher%20features%20and%20details/05_telemetry_crash_diagnosis_reports_and_pdf.md), [`00-master-report.md`](./00-master-report.md)

---

## 1. Problem, Visible Impact & Root Cause

1. **Vector PDF Plot Diverges from `ProjectHealthChart.jsx` (`backend/core/pdf_report_service.py`):**
   - `frontend/src/components/ProjectHealthChart.jsx` and `frontend/src/index.css` draw:
     - Plot backdrop `--canvas`/`--field` (`#011425`) inside `--surface` (`#242424`), with series colors: VUs `#5C7C89` (`--line`) with `0.20` area fill, P95 Latency `#9DE5BF` (`--success`), Error Rate `#FCA5A5` (`--danger`), Throughput `#C4CFD4` (`--muted`, dashed).
     - `Smooth` (`--success` @ `5.5%`), `Slowing` (`--warning` @ `10%`), and `Overloaded` (`--accent` @ `10%`) horizontal bands plus the dashed `effective_p95_ceiling_ms` line and matching latency Y-scale (`max(max_lat, ceiling * 1.15)` when ceiling is in `<= 2 * max_lat`, else `max(max_lat, 200)`).
   - **Root Cause:** `pdf_report_service.py` used mismatched colors (`#D2EAFF`, `#F87171`, `#FFFFFF`, `#74B2C9`), omitted the VU area fill, omitted `effective_p95_ceiling_ms` and zone shading (`Smooth` / `Slowing` / `Overloaded`), used naive `error_pct` scaling, and drew `headline`, `capacity_reason`, and `first failure` via single-line truncating `_label(...)` calls at hardcoded Y coordinates (`404`, `384`, `369`, `346`, `324`) that truncated long strings with `...` and risked overlapping/clipping.

---

## 2. Expected Behavior & Acceptance Criteria

1. `backend/core/pdf_report_service.py` remains 100% vector `reportlab` output (`b"/Subtype /Image" not in pdf`).
2. `_plot(pdf, points, failure, latency_ceiling)` renders:
   - Exact palette-matched series colors (`#5C7C89` VUs + `0.20` filled area polygon, `#9DE5BF` P95 latency, `#FCA5A5` Error rate & trip marker, `#C4CFD4` muted dashed Throughput).
   - Matching `ProjectHealthChart.jsx` latency Y-scale (`ceilingInRange` + `latency_ceiling * 1.15` vs `200` floor) and 10%-step error Y-scale (`min(100, max(10, ceil(max_err / 10) * 10))`).
   - `Smooth`, `Slowing`, and `Overloaded` shaded horizontal bands + dashed `effective_p95_ceiling_ms` line when `show_ceiling` holds, plus clean zone labels and `CANVAS` plot track inside `SURFACE` panel.
3. `render_run_pdf` wraps long `headline`, `capacity_reason`, and `first failure` lines cleanly with `simpleSplit` and advances a dynamic `y` cursor with automatic page breaks before `"Endpoint failure breakdown"` (zero single-line truncation on summary headlines/reasons).
4. PDF verification test checks clean multi-line PDF generation without raster images, validates valid vector PDF content streams (no truncated headline markers / valid stream length), and handles both with and without `effective_p95_ceiling_ms` / long `headline` / `capacity_reason`.

---

## 3. Detailed Implementation Prompt & Ordered Steps

1. Update [`backend/core/pdf_report_service.py`](../../../backend/core/pdf_report_service.py):
   - Align colors (`VUS = HexColor("#5C7C89")`, `LATENCY = HexColor("#9DE5BF")`, `TRIP = HexColor("#FCA5A5")`, `MUTED = HexColor("#C4CFD4")`, `WARNING = HexColor("#FCD090")`), VU filled polygon under `active_vus`, `Smooth`/`Slowing`/`Overloaded` translucent bands, dashed P95 ceiling line (`effective_p95_ceiling_ms`), and matching Y-scales.
   - Add dynamic wrapped paragraph rendering (`_draw_wrapped`) for `headline`, `capacity_reason`, `first failure` notice, and dynamic `y` flow down to `"Endpoint failure breakdown"` (plus pagination safety).
2. Enhance [`supporting files/testing/unit/test_part5_reports.py`](../../testing/unit/test_part5_reports.py) to test vector PDF generation with a long `headline`/`capacity_reason` + `effective_p95_ceiling_ms`, confirming valid `%PDF-` bytes, zero `/Subtype /Image` raster embeds, and clean stream output (`Overloaded` / `Slowing` / `Smooth` + full wrapped text present in PDF drawing ops when compression disabled in unit helper or verified via `render_run_pdf` stream inspection).
3. Run `pytest "supporting files/testing/unit/test_part5_reports.py"` and `verify_docs_integrity.py`, then record verification in `SEC-2B-04-result.md` and [`00-master-report.md`](./00-master-report.md).
