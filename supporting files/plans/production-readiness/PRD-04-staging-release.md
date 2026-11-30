# PRD-04 — Heavy 2,000+ VU Benchmarks, Staging Deploy & Launch Drills

## Implementation prompt

Create a deterministic loopback-only mock and benchmark. Exercise the same process workers, admission, and report path as the application. Capture measured concurrency at the mock, total requests, worker RAM, descriptors, latency, event-loop lag, and stop timing. Use the Linux backend image with no container network access and the same descriptor limits as Compose. Benchmark console operators separately in dedicated staging.

Extend the deployment and recovery runbook with environment prerequisites, tested image tags and digests, the live HTTPS/WSS and Supabase account matrix, and the disposable-project restore and failover procedure. Save a release evidence checklist and update the unreleased changelog. Prepare the candidate version only after dedicated staging acceptance and complete publication through the repository owner.
