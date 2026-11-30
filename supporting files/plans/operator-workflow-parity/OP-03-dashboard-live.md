# OP-03 — Dashboard and live run

Priority 3 in the [operator audit](source-audit.txt).

## Reference and baseline

Read the sibling OverviewBoxes and ProjectHealthChart, then trace Workspace, DashboardView, runMonitor, and LoadEngine. The reference shows distinct unverified and empty-result states and pointer inspection. The app displays throughput and has revision ordering and an HTTP fallback. Its chart is built from snapshots received by the tab. Reloading removes earlier observations even while the engine has those samples. The audit also showed a 47.5 ms p95 for 3 ms observations due to interpolation within a 50 ms bucket.

## Execution prompt

1. Restore reference-like empty-state hierarchy for target and latest result, visibly distinguish a history read failure, and keep the run controls, resource indicator, throughput, and post-run report actions.
2. Add health ranges using the configured latency ceiling, nearest-sample pointer inspection, and a keyboard-accessible timeline input. Retain four series, meaningful chart labels, and the failure marker.
3. On initial WebSocket attach and when HTTP fallback starts, use the existing authenticated run status to retrieve at most 120 seconds of owner-scoped measured timeline. Keep ordinary frames compact and show no fabricated points. Leave the disconnect watchdog and stop logic in place. Surface a finished run whose report is still being saved or unavailable.
4. Use bounded millisecond histogram bins for new telemetry in all engine paths and retain compatibility with historical run data. Prove a uniform 3 ms fixture reports 3 ms. Test live history bootstrap, revision ordering, clipped history, and the loopback run and reload through the authenticated workspace.
5. Run the existing engine tests, Node tests, and production build. Roll back by reverting the source. Old run rows are read as stored.

The final report recommendation algorithm belongs to OP-08. Keep all traffic limited to the disposable loopback fixture during verification.
