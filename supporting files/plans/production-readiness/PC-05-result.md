# PC-05 — Operations alerts and readiness

**Status:** Production worker readiness implemented and verified locally. Hosted alert delivery remains open.

`/readyz` now reports 503 if either safety watcher has stopped or if an active run's process or embedded task has failed. An idle coordinator and normal worker completions are healthy. The process liveness endpoint stays available during worker failures.

The focused regression verifies the production HTTP response with working PostgreSQL, a terminated safety watcher, an active worker failure, and a database outage. It also exercises normal and abnormal worker exits without starting a run. The hosted gate still needs the dedicated staging environment and a private alert receiver.
