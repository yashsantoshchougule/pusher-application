# FR-02 — Multi-server coordination

**Status:** The distributed acceptance gate is blocked on FR-01 and a second dedicated coordinator. The current Compose override directs load requests to one private coordinator, and migration 008 already provides cross-process lease ownership and durable cancellation.

The next acceptance run uses the isolated staging PostgreSQL project, two API replicas and two coordinators. It must demonstrate that one operator gets one run, a reconnect reaches the same run, work can be cancelled across replicas, and interrupted coordinators cannot write stale results. Use the staging fixture for all traffic. The [existing distributed plan](PRD-01-distributed-capacity.md) describes the outstanding work in detail.
