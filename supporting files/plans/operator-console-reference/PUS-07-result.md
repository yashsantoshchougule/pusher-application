# PUS-07 — Dashboard and report charts omit capacity context and chart scales

[Master](MASTER.md) · [Implementation prompt](PUS-07-telemetry-capacity.md).

History now returns a bounded capacity reason. The dashboard links the latest run and uses the active run's latency ceiling. The shared chart displays latency and error scales, the latency threshold, and sample maxima. The comparison API and interface show relative changes, a regression verdict, and incompatibility messages. The capacity estimate continues to use this web application's sampled safety thresholds.

The reporting suite passed four tests, including filtered cursor pagination under 25 KB, regression with higher throughput, incompatible traffic modes, tenant isolation, and exports. The offline smoke confirmed one completed sandbox run, dashboard history metadata, and JSON and vector PDF delivery.

Result — Resolved in the application.
