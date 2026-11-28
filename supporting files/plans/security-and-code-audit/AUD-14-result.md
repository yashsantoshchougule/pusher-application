# AUD-14 Host limits, startup mode, and logging need defensive defaults

**Status:** Resolved in local verification.

Startup validates supported modes, exact origins, and HTTPS provider configuration. The supported Uvicorn entry point uses one control-plane worker and structured logs without raw access logs. HTTP exceptions record the route and error type without raw exception values. Failed-persistence records store the exception class. The explicit auth verifier uses the rate limit and account-state check, and upstream health checks are shared.

- Plan: [AUD-14](AUD-14-startup-and-logging.md). Master: [audit](00-master-audit.md).
- The full Python suite passed 45 tests. The new startup and logging tests cover invalid origin settings and synthetic secrets in exception messages and URLs. Python's installed package audit reported no known vulnerabilities.
- A compatible HTTPS proxy must still preserve the expected request and WebSocket headers in deployment.
