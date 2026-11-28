# AUD-07 HTTP and journey payload limits fail at the wrong boundary

**Priority:** Must fix, seventh in [the master audit](00-master-audit.md).

## Implementation prompt

1. Bound inbound request bodies at the ASGI receive boundary and truncate validation errors to safe field locations and fixed messages.
2. Set the configured journey payload cap to 4,096 UTF-8 bytes. Enforce the same cap after interpolation. Disallow operator overrides of authority and transport-managed headers.
3. Negotiate identity encoding for ownership and metadata probes, reject encoded control-plane responses, and stream raw bytes within the documented read bound. For load requests count bounded wire bytes with automatic decompression disabled. Disallow encoded body capture when a journey needs JSON.
4. Verify the request and response behavior in-process or against an isolated loopback fixture. Include byte-count, secret redaction, controlled request headers, and normal journey cases.
