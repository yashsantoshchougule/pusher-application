# PUS-15 — Standalone backend outage

[Master](MASTER.md) · [Investigation and repair](PUS-15-backend-outage.md).

The standalone frontend served the console on port 31512 while its backend port, 31513, had no listener. Vite generated plain-text 500 responses for the failed connections. The database passed a read-only integrity check. The reason the original backend stopped listening remains unknown.

Restarted the backend at the same address with the existing offline SQLite database. Rechecked the original frontend after the restart. Readiness, session, target, traffic configuration, journey, history, profile, status, and the previously saved report all returned HTTP 200. The backend accepted the console's WebSocket. The original instance remained reachable at the follow-up check.

The development proxy now returns a JSON 503 with a recovery message when it cannot connect upstream. Genuine FastAPI errors retain their original response. The session and workspace screens have retry or reload controls.

The proxy regression fixture verified disconnect, recovery, and pass-through of a genuine upstream 500. The 57 backend tests, seven frontend tests, loopback console smoke, production build, bundle-size gate, and document integrity checks passed.

Result — Local service restored and verified through its original frontend API. Chrome tab automation was unavailable during the follow-up.
