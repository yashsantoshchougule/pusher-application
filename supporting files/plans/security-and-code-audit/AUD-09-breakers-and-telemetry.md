# AUD-09 Safety and telemetry decisions disagree with policy

**Priority:** Must fix, ninth in [the master audit](00-master-audit.md).

## Implementation prompt

1. Carry a boolean WAF signature from the HTTP layer into the breaker. Keep its body preview within the existing cap and discard raw response text at the worker boundary.
2. Apply the documented connection-drop thresholds, five-second rolling window, and 20-sample, strictly-above-50-percent CDN warning.
3. Enforce the worker-count RAM cap and disable switch. Compare isolated spawned-worker RSS against the reservation. For embedded runs use modeled per-run memory and identify it as estimated because the process is shared.
4. Bound worker telemetry samples, check Guard expiry before issuing requests, and make the sandbox-only trip simulation actually exercise cancellation.
5. Update the deterministic safety tests and run the existing loopback suite. Record remaining load and staging limits.
