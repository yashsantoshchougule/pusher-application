# AUD-05 WebSocket credentials and lifecycle need hardening

**Priority:** Must fix, fifth in [the master audit](00-master-audit.md).

## Implementation prompt

1. Remove query-string authentication. Preserve CLI Authorization headers and support browser clients offering the `bearer` subprotocol followed by their access token. Select only the fixed subprotocol name in the acceptance response.
2. Interpret JWT expiration using the same integer representation as PyJWT. Allow the explicit offline loopback actor to have no token expiry.
3. Bound all telemetry writes and watch ASGI disconnects even while telemetry is idle. Remove the owner's watcher and cancel pending queue tasks immediately at teardown.
4. Exercise origin checks, authenticated connections, per-owner isolation, query rejection, expiry, and idle disconnect locally.
