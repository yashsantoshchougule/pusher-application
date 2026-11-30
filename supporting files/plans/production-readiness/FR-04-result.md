# FR-04 — External uptime and browser error reporting

**Status:** Repository implementation and synthetic checks passed. Live acceptance needs a deployed staging app and an alert receiver.

Authenticated workspace render failures feed the existing redacted operations collector. Payloads contain only a known workspace view. The monitor deduplicates repeated reports and restores them to the next sample when webhook delivery fails. The application-level error screen still handles pre-sign-in errors locally.

The GitHub Actions watchdog checks the console's production-mode liveness and PostgreSQL readiness every ten minutes when its staging origin is configured. Synthetic tests passed for success, a wrong database mode, clean failure payloads, and missing or insecure settings. Verify the default-branch schedule and delivery to the staging collector once FR-01 is ready.

The loopback console smoke confirmed that a valid view report returns HTTP 204 and a payload that includes a stack is rejected. It also passed the existing sandbox journey and export checks. The workflow YAML parsed and the complete application build passed.
