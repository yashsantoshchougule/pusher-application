# PUS-15 — The standalone console reports HTTP 500 across pages when the backend is unavailable

[Master](MASTER.md).

The standalone frontend at port 31512 served the app, but all proxied API requests returned a plain-text 500 without the FastAPI request ID. Its configured backend at port 31513 had no listener. The existing SQLite file passed a read-only integrity check. Restore the backend at the same origin with the same offline database and verify all shared reads through the original frontend. Preserve the saved run.

Give development proxy connection failures a specific 503 response and leave backend responses intact. Make retry accessible in both the workspace and the session check. Verify failure and recovery with a disposable loopback proxy fixture, then check the original console and standard test gates.
