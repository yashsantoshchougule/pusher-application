# RP-03 — Dashboard and live run

## Implementation prompt

The reference chooses the newest passing scorecard and displays the latest outcome separately. The application uses the newest history item for both. Update the repository, report router, and Dashboard to return both in one owner-scoped read. Use the newest run as the scorecard fallback if none passed. Exclude archives and sort by creation time and run ID.

Use existing aggregate counters for the reference live HTTP breakdown and cache-hit percentage. Pass the first recorded failure second to the existing chart and render a dismissible, run-scoped failure or stop notice with the report action. Derive the marker from bounded counters, without adding work to the outbound request path. Per-step live aggregation is verified under RP-06 and detailed per-endpoint diagnosis under RP-07.

Exercise a passing run followed by a trip, no passing run, a different owner and an archive through the authenticated API. Verify status snapshot and build behavior. The existing summary fields and owner index can support the query. Roll back the dashboard endpoint and display together if required.
