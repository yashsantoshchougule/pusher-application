# AUD-05 WebSocket credentials and lifecycle need hardening

**Status:** Resolved in local verification.

Telemetry rejects query-string credentials and supports a Bearer authorization header or the browser subprotocol pair. The server selects only the fixed protocol name. Deadline checks normalize the verified expiration claim, each telemetry write has a deadline, and disconnects remove watchers while idle.

- Plan: [AUD-05](AUD-05-websocket.md). Master: [audit](00-master-audit.md).
- Nine Part 4 tests passed, including WebSocket origin rejection, query rejection, string expiry, and successful subprotocol negotiation.
- A future frontend monitor must use the new subprotocol contract. Proxy header behavior remains a staging check.
