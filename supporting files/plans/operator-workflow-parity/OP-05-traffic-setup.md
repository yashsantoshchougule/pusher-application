# OP-05 — Traffic Setup

Priority 5 in the [operator audit](source-audit.txt).

## Reference and baseline

The sibling TrafficSetupView shows phase rows and advisories for short steps and duplicated concurrency. Its warning hardcodes a ten-second example. The app engine's effective rolling window is five seconds and the request timeout can be changed. The app already caps RAM and VUs and exposes six modes, while its loopback banner can push the two-column form down.

## Execution prompt

1. Compare preparation, schedule and save pathways. Add meaningful Step-Ramp advisories using actual stage lengths, the server's rolling window, the configured timeout, and distinct VU levels. The messages must follow the freshly edited duration and timeout.
2. Keep the three primary mode choices, advanced modes, resource ceilings, validation, and both submit actions. Show the same-host warning when the sandbox is selected and keep it within the traffic panels to preserve the reference layout.
3. Verify short and long schedules, a custom timeout, single-tier evidence, and non-ramp modes via Node tests. Inspect the loopback setup and rerun smoke verification for a saved profile and capped test. No schema or threshold behavior change is required.
