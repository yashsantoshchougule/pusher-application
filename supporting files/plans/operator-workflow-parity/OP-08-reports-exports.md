# OP-08 — Reports and exports

Priority 8 in the [operator audit](source-audit.txt).

## Reference and baseline

Read the sibling ReportsView, tier aggregation and knee logic, and ReportLab chart. The sibling groups healthy measured VU tiers, requires at least three, then checks marginal throughput and latency. The app selects the fastest safe interval even with one tier, shows a generic report empty state, loads one recent page, and exports four separate small PDF plots. The app has stronger compare warnings, paginated details, four plotted metrics, file export ownership, and bounded PDF work.

## Execution prompt

1. Use measured positive-throughput tiers and the sibling's health and slope criteria. Require at least three healthy tiers before publishing recommended capacity, and describe cases where the run did not reach a saturation knee. Keep the prior estimator's historical value available as a best-observed value with clear provenance. Tag new millisecond-histogram runs so a comparison cannot silently treat them as equivalent to old coarse distributions.
2. Restore a dedicated no-runs CTA, preserve load and error states, and let the operator fetch older runs using the existing cursor from either report tab. Keep cross-navigation from History and the before-and-after flow.
3. Match the reference PDF's integrated vector health chart, first failure marker, scannable KPI header and endpoint breakdown. Preserve the throughput trace and safe sanitized input handling. Use the same normalized report as JSON and UI.
4. Verify a one-tier run, flat healthy tiers, a throughput or latency inflection, historical output, cross-version comparison, and vector PDF content. Run the report suite and loopback export, then render a test PDF for inspection if a renderer is available.

No database schema change. New scope values use the existing text field. Historical records stay available.
