# PUS-07 — Dashboard and report charts omit capacity context and chart scales

Must Fix. [Master](MASTER.md).

The screenshots show the selected run ID, a reason for recommended load, and named chart scales. The history SQL already selects the capacity reason, but the compact serializer drops it. Add a bounded and redacted reason without fetching timelines or changing history's byte budget. Use it for the latest scorecard and link its full run ID. Share the chart across live, history, and report views. Give latency and errors labeled independent scales, draw the configured latency boundary when known, retain the failure marker, VUs, and throughput, and show observed maxima. Keep limits supplied by the relevant run or report so historical charts never use the next run's settings.

Verify compact history with an existing sample report, the 25 KB response gate, dashboard source and production build, and the offline run/export smoke.

Add the reference regression verdict, comparability warnings, and percentage changes to the owner-scoped comparison response. Keep the raw deltas visible when a setup difference prevents a fair verdict.
