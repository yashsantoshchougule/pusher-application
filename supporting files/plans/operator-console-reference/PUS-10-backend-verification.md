# PUS-10 — Reference backend behavior needs contract and environment verification

[Master](MASTER.md).

Compare each route group in the sibling application's auth, profile, target, traffic, load, journey, and report routers with the web application's router and normal caller. Check owner scoping, request requirements, data persistence, and local and cloud mode behavior. Verify via the complete Python suite, frontend unit suite, production build and bundle gate, local PostgreSQL migration checks, and a loopback run with disposable data.

Check whether the private hosted database connection is configured without printing any credentials. Record which production behaviors require an authenticated deployment for verification. Confirm the reference page sizing in Chrome when browser access is available.
