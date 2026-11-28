# AUD-09 Safety and telemetry decisions disagree with policy

**Status:** Resolved in local verification.

The safety checks use the documented connection thresholds and a five-second rolling window. Header-only WAF signals reach the breaker, and safety samples have a fixed forwarding cap. CDN warnings require at least 20 requests and a strict majority of cache hits. Worker counts observe the RAM limit. Spawned-worker telemetry uses each run's worker RSS, and embedded-run memory is marked as estimated. The local sandbox simulation requests a trip without increasing traffic.

- Plan: [AUD-09](AUD-09-breakers-and-telemetry.md). Master: [audit](00-master-audit.md).
- Thirteen Part 4 tests passed. They include header-only WAF detection, CDN boundary cases, rolling-window eviction, and low-RAM fallback to embedded mode.
- Worker-local safety stops favor conservative behavior when a shard sees repeated failures. High-concurrency production calibration remains outside local verification.
