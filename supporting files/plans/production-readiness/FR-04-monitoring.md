# FR-04 — External uptime and browser error reporting

**Priority and source:** Fourth fully remaining item in the approved Pusher implementation plan.

Add workspace render-failure reporting through the existing authenticated same-origin API and redacted operations collector. Send only a recognized workspace view identifier. Keep the current recovery screen, deduplicate one event per view per sample, retain events after delivery failure, and test both authorization and field rejection.

Run the external staging health check from a GitHub-hosted runner with an HTTPS health URL and a private alert receiver configured by the owner. Validate the existing process and database health responses, fail the workflow if either check fails, and send the staging collector a fixed failure event without returning response content. Verify normal and failed delivery using synthetic health responses and rerun the application verification gates. Hosted delivery remains open until FR-01 supplies a staging endpoint and an alert destination.
