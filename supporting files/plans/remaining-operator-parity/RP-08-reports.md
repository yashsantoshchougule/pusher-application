# RP-08 — Reports and exports

## Implementation prompt

When Compare opens directly and two runs are ready, select the second-most-recent as baseline and newest as follow-up, then request their comparison. Keep explicit selections from History and manual selectors. Disable edits during the compare request. With fewer than two runs, keep manual selection available and explain the missing prerequisite.

Extend the existing vector PDF with mode, UTC timestamp, elapsed/planned duration, first-failure summary, and the normalized endpoint diagnostics added in RP-07. Keep the existing vector chart. Paginate endpoint rows using the space available on the first and continuation pages and preserve absent legacy values. JSON already exports the normalized response.

Use a local fixture with enough endpoints to span pages and render it using Poppler. Verify text and bounds, JSON parity, owner isolation, continuation headings, and the run selector order. Run the backend report tests, Node tests, build and bundle gate.
