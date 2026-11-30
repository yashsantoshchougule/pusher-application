# PC-05 — Operations alerts and readiness

**Source and priority:** Fifth partially complete item in the Pusher project audit.

The startup path runs long-lived Guard and run-lease watchers, and each active run owns embedded tasks or child processes. The readiness route currently reports success based on database access alone.

Report production readiness only while the database responds, both safety watchers are running, and active run workers have no observed failure. Treat an idle coordinator and normally completed workers as healthy. Report a generic 503 if a worker or safety watcher has stopped unexpectedly. Keep `/healthz` suitable for process liveness. Continue using the existing operations collector for hosted alerts.

Test healthy, idle and failed coordinator/worker cases without starting target traffic. Hosted delivery still requires staging and a configured receiver.
